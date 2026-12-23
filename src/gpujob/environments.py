"""Resolve the invoking shell once. Workers consume the frozen descriptor, never their own login state."""
import os, re, shutil, sys, shlex
from pathlib import Path as P
import config as c
import agentops
from worker import need, Problem, lock, stamp, digest, safe, walk, signature
from mappings import enforce, budget


def activation():
    for var in ["VIRTUAL_ENV", "CONDA_PREFIX"]:
        if os.environ.get(var):
            path = P(os.environ[var]) / "bin/python"
            need(path.is_file(), "broken " + var + ": " + str(path), "SOURCE_ENV")
            return str(path), var
    path = shutil.which("python3")
    if path and P(path).parent == c.BIN.parent and (P(path).parent.parent / "pyvenv.cfg").exists():
        return "/usr/bin/python3", "default"
    if path and not path.startswith(("/usr/bin/", "/bin/")):
        return path, "PATH"
    return path or "/usr/bin/python3", "default"


def brief(x):
    return {k: x[k] for k in ("exe", "arch", "python", "abi", "libc", "fingerprint", "torch_cuda")}


def pins(root):
    path = next(
        (root / k for k in ("requirements.lock", "requirements.txt") if (root / k).is_file()), None
    )
    if not path:
        return {}, None
    need(safe(path).stat().st_size <= 1024 * 1024, "lock too large", "LOCK")
    req = {}
    for i, line in enumerate(path.read_text().splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([a-zA-Z0-9][\w.-]*)\s*==\s*([a-zA-Z0-9][\w.+-]*)", line)
        need(m, f"{path.name}:{i} needs a portable exact version or --env mapping", "LOCK")
        key = re.sub("[-_.]+", "-", m[1]).lower()
        need(key not in req or req[key] == m[2], "conflicting package " + key, "LOCK")
        req[key] = m[2]
    return req, stamp(path)[1]


def freeze(root, a, requested, opts):
    mode = a.env_mode or opts.get("env_mode", "auto")
    need(mode in ("auto", "pack", "rebuild", "docker", "mapped"), "unknown environment mode")
    py, where = activation()
    mapped = c.registry("env")
    hits = [k for k, v in mapped.items() if v.get(c.settings()["local"]) == py]
    if requested is None and where != "default" and mode in ("auto", "mapped"):
        need(
            len(hits) <= 1,
            "multiple matches: " + ", ".join(hits) + "; pass --env NAME",
            "AMBIGUOUS",
        )
        if hits:
            requested = hits[0]
    if requested and requested != "system":
        need(requested in mapped, "unknown environment " + requested, "ENV")
        py = mapped[requested].get(c.settings()["local"], py)
        where = "mapping"
    if requested == "system":
        py = "/usr/bin/python3"
        where = "system"
    src = agentops.inspect_python(py)
    try:
        req, lock_id = pins(root)
    except Problem:
        if not requested or mode not in ("auto", "mapped"):
            raise
        req = {}
        lock_id = "external-mapping"
    if not requested and mode == "auto" and not lock_id:
        for other in (
            "poetry.lock",
            "uv.lock",
            "environment.yml",
            "Pipfile.lock",
            "conda-lock.yml",
        ):
            need(
                not (root / other).exists(),
                other + " needs a validated --env or requirements.lock",
                "LOCK",
            )
    wheelhouse = P(getattr(a, "wheelhouse", None) or root / "gpujob-wheels").absolute()
    return dict(
        mode=mode,
        source=src,
        origin=where,
        requested=requested,
        locations=mapped.get(requested, {}),
        pins=req,
        lock=lock_id,
        wheels=str(wheelhouse),
        image=getattr(a, "image", None) or opts.get("image"),
        builders=c.registry("builders"),
    )


def libraries(x, req):
    return {
        k: dict(expected=v, actual=x["packages"].get(k))
        for k, v in req.items()
        if x["packages"].get(k) != v
    }


def package_source(src, limits):
    need(
        src["venv"] and not src["editable"] and not src["extensions"],
        "pack requires a relocatable pure Python venv",
        "PORTABILITY",
    )
    root = safe(P(src["site"]))
    need(P(src["prefix"]) in root.parents, "external site-packages", "PORTABILITY")
    items = {}
    total = 0
    for path in walk(root):
        k = str(path.relative_to(root))
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        from project import sensitive

        need(
            not sensitive(k)
            and path.suffix not in (".pth", ".so", ".a", ".dll", ".pyd", ".dylib", ".egg-link")
            and path.name != "direct_url.json",
            "non-portable file " + k,
            "PORTABILITY",
        )
        total += signature(path)[2]
        enforce(dict(env=total), limits)
        blob = path.read_bytes()
        need(
            b"\x7fELF" not in blob and src["prefix"].encode() not in blob,
            "native library or fixed prefix " + k,
            "PORTABILITY",
        )
        items[k] = stamp(path)
    return root, items


def wheel_files(path, req, limits):
    items = {}
    total = 0
    if not req:
        return path, items
    need(
        path.is_dir(),
        "supply offline --wheelhouse or --env for " + ", ".join(sorted(req)[:8]),
        "DEPENDENCY",
    )
    found = set()
    for f in path.glob("*.whl"):
        pieces = f.name.split("-")
        need(len(pieces) >= 5 and re.fullmatch("[a-zA-Z0-9_+.-]+", f.name), "invalid wheel name")
        name = pieces[0].lower().replace("_", "-")
        if req.get(name) != pieces[1]:
            continue
        total += signature(f)[2]
        enforce(dict(env=total), limits)
        items[f.name] = stamp(f)
        found.add(name)
    need(
        not (req.keys() - found),
        "missing target wheels: " + ", ".join(sorted(req.keys() - found)[:8]),
        "DEPENDENCY",
    )
    return path, items


def recipe_for(node, f, base, requires, limits):
    src = f["source"]
    key = node["name"]
    mode = f["mode"]
    image = f["image"]
    same = all(src[k] == base[k] for k in ("implementation", "arch", "abi", "os", "libc", "python"))
    if mode == "pack":
        need(same, "pack would cross platform or ABI; use rebuild or mapped", "PORTABILITY")
    can_pack = (
        same and src["venv"] and not src["extensions"] and not src["editable"] and not f["lock"]
    )
    if mode == "auto":
        mode = (
            "pack"
            if can_pack
            else "docker"
            if image and c.rpc(node, "env_docker").get("rootless")
            else "rebuild"
        )
    need(
        not src["editable"] or f["lock"],
        "editable dependencies require explicit source or pinned wheels",
        "PORTABILITY",
    )
    req = (
        f["pins"]
        if f["lock"]
        else {k: v for k, v in src["packages"].items() if k not in ("setuptools", "wheel", "pip")}
    )
    need(
        not src["conda"] or f["lock"] or mode == "pack",
        "Conda binary builds require an explicit portable lock or mapping",
        "PORTABILITY",
    )
    for k, v in req.items():
        need(
            re.fullmatch(r"[a-z0-9][a-z0-9-]*", k) and re.fullmatch(r"[\w.+-]+", v),
            "unsafe package pin",
            "LOCK",
        )
    if mode == "pack":
        try:
            folder, items = package_source(src, limits)
        except Problem as e:
            if e.code != "PORTABILITY" or f["mode"] != "auto":
                raise
            mode = "rebuild"
    if mode == "docker":
        docker = c.rpc(node, "env_docker")
        need(
            docker.get("rootless"),
            "need existing rootless Docker; check docker info or --env-mode rebuild",
            "DOCKER",
        )
        need(
            image and re.fullmatch("[A-Za-z0-9./_-]+@sha256:[a-f0-9]{64}", image),
            "supply --image repository@sha256:DIGEST",
            "DOCKER",
        )
    if mode != "pack":
        if mode != "docker":
            need(
                base["python"].split(".")[:2] == src["python"].split(".")[:2],
                "target requires Python "
                + src["python"]
                + "; register env builder "
                + key
                + " /absolute/python",
                "PORTABILITY",
            )
            need(not req or base["ensurepip"], "builder has no ensurepip; set env builder", "ENV")
        folder, items = wheel_files(P(f["wheels"]), req, limits)
    volume = sum(v[0] for v in items.values())
    recipe = dict(
        method=mode,
        source=src["fingerprint"],
        platform=base["fingerprint"],
        base=base["exe"],
        lock=f["lock"],
        pins=req,
        payload=items,
        peak=volume * 4 + 256 * 2**20,
        imports=sorted(set(requires)),
        format=1,
    )
    if mode == "docker":
        manifest = "FROM " + image + "\n"
        if items:
            manifest += (
                "COPY wheels/ /wheels/\nRUN python -m pip install --no-cache-dir --no-index --find-links=/wheels "
                + " ".join(k + "==" + req[k] for k in sorted(req))
                + " && python -m pip check\n"
            )
        need(all(re.fullmatch(r"[a-zA-Z_]\w*", m) for m in requires), "invalid module")
        check = "import sys;assert sys.version_info[:2]==" + str(
            tuple(map(int, src["python"].split(".")[:2]))
        )
        if requires:
            check += ";import " + ",".join(sorted(requires))
        manifest += "RUN python -I -B -c " + shlex.quote(check) + "\n"
        recipe.update(image=image, dockerfile=manifest)
    return recipe, str(folder)


def select(n, f, requires, limits):
    key = n["name"]
    src = f["source"]
    mode = f["mode"]
    requested = f["requested"]
    local = key == c.settings()["local"]
    forced = mode in ("pack", "docker", "rebuild")
    path = f["locations"].get(key)
    mapped = bool(requested and requested != "system" and not forced)
    if mapped or mode == "mapped":
        need(path, "no mapping for " + key + "; use env map", "ENV")
    default = (
        (f["origin"] == "system" or (f["origin"] == "default" and not f["lock"]))
        and not forced
        and not mapped
    )
    native = not forced and (mapped or default or local and not f["lock"])
    builder = f["builders"].get(key, {}).get("python", "/usr/bin/python3")
    py = (path if mapped else src["exe"] if local else "/usr/bin/python3") if native else builder
    base = c.rpc(n, "env_inspect", python=py)
    diff = libraries(base, f["pins"])
    framework_keys = (
        "torch",
        "torchvision",
        "numpy",
        "transformers",
        "accelerate",
        "deepspeed",
        "triton",
    )
    changes = {
        k: [src["packages"].get(k), base["packages"].get(k)]
        for k in framework_keys
        if src["packages"].get(k) != base["packages"].get(k)
    }
    notes = dict(
        source=brief(src),
        target=brief(base),
        origin=f["origin"],
        mode=mode,
        dependency_diff=diff,
        framework_diff=changes,
        lock=f["lock"],
        platform_changed=src["arch"] != base["arch"],
    )
    if native:
        need(not diff, "mapped dependency mismatch " + str(diff)[:300], "DEPENDENCY")
        return dict(
            notes,
            method="mapped" if mapped else "native" if local else "node-system",
            python=base["exe"],
            fingerprint=base["fingerprint"],
            ready=True,
            cache_hit=False,
            upload_bytes=0,
            peak=0,
        )
    recipe, folder = recipe_for(n, f, base, requires, limits)
    ident = digest(recipe)
    z = c.rpc(n, "env_lookup", key=ident, recipe=recipe)
    return dict(
        notes,
        method=recipe["method"],
        python=z.get(
            "python",
            "python"
            if recipe["method"] == "docker"
            else str(P(n["volume"]["work"]) / "managed-envs" / ident / "bin/python"),
        ),
        fingerprint=ident,
        ready=z["ready"],
        cache_hit=z["ready"],
        upload_bytes=0 if z["ready"] or local else sum(v[0] for v in recipe["payload"].values()),
        peak=0 if z["ready"] else recipe["peak"],
        recipe=recipe,
        folder=folder,
        image=z.get("image"),
    )


def summary(s):
    if not s:
        return {}
    data = {k: v for k, v in s.items() if k not in ("recipe", "folder")}
    if s.get("method") == "docker":
        data["dockerfile"] = s["recipe"]["dockerfile"]
    return data


def prepare(n, ctx):
    if ctx["ready"]:
        return summary(ctx)
    key = ctx["fingerprint"]
    recipe = ctx["recipe"]
    kw = dict(key=key, recipe=recipe, reserve=c.settings()["reserve_gib"] << 30)
    with lock(c.CFG / ("prepare-" + key + ".lock"), True):
        step = c.rpc(n, "env_begin", **kw)
        if "upload" not in step:
            return dict(summary(ctx), ready=True, cache_hit=True, upload_bytes=0)
        tx = c.transfer(n, P(ctx["folder"]), P(step["upload"]), recipe["payload"], True)
        z = c.rpc(n, "env_build", **kw)
        return dict(
            summary(ctx),
            ready=True,
            python=z["python"],
            disk_bytes=z["bytes"],
            image=z.get("image"),
            transfer=tx,
            build_seconds=z["seconds"],
        )


def wizard(key=None):
    need(sys.stdin.isatty(), "env map NAME NODE:/path/to/python", "MISSING")
    name = input("Environment name: ").strip()
    node = key or input("Node: ").strip()
    path = input("Target Python: ").strip()
    return save(name, node + ":" + path, None, False)


def save(alias, target, src, replace):
    key, _, py = target.partition(":")
    need(key in c.nodes() and py.startswith("/"), "expected NODE:/absolute/python", "ENV")
    local = c.settings()["local"]
    if alias.startswith("/"):
        src = alias
        alias = P(alias).parent.parent.name
    file = c.CFG / "env" / (c.name(alias) + ".toml")
    obj = c.toml(file) if file.exists() else {}
    obj.setdefault(local, src or activation()[0])
    need(replace or key not in obj or obj[key] == py, "mapping exists; pass --replace", "CONFLICT")
    if src:
        obj[local] = src
    obj[key] = py
    verified = {k: brief(c.rpc(c.nodes()[k], "env_inspect", python=v)) for k, v in obj.items()}
    c.save_toml(file, obj, True)
    return dict(name=alias, validated=verified)


def cli(a):
    op = a.op
    if op == "inspect":
        py, source = activation()
        return dict(
            agentops.inspect_python(py),
            origin=source,
            locks=[
                k
                for k in (
                    "requirements.lock",
                    "requirements.txt",
                    "uv.lock",
                    "pyproject.toml",
                    "environment.yml",
                )
                if P(k).is_file()
            ],
        )
    if op == "map":
        if not a.name and not a.json:
            return wizard()
        need(a.name and a.target, "env map NAME NODE:/path", "MISSING")
        return save(a.name, a.target, a.local, a.replace)
    if op == "unmap":
        file = c.CFG / "env" / (c.name(a.name) + ".toml")
        obj = c.toml(file)
        need(a.target in obj, "env unmap NAME NODE", "MISSING")
        del obj[a.target]
        c.save_toml(file, obj, True)
        return obj
    if op == "check":
        return {
            k: brief(c.rpc(c.nodes()[k], "env_inspect", python=v))
            for k, v in c.registry("env")[c.name(a.name)].items()
        }
    if op == "cache" and not a.name:
        return {k: c.rpc(n, "env_cache") for k, n in c.nodes().items()}
    n = c.nodes()[c.name(a.name)]
    if op == "builder":
        need(a.target and a.target.startswith("/"), "env builder NODE /absolute/python", "MISSING")
        x = c.rpc(n, "env_inspect", python=a.target)
        c.save_toml(c.CFG / "builders" / (a.name + ".toml"), dict(python=a.target), a.replace)
        return brief(x)
    if op == "cache":
        return c.rpc(n, "env_cache")
    if op == "prune":
        import cluster

        need(a.target, "env prune NODE FINGERPRINT [--apply]", "MISSING")
        with lock(c.CFG / "register.lock", True), lock(
            c.CFG / ("prepare-" + c.name(a.target) + ".lock"), True
        ):
            need(
                not cluster.active(a.name), "active jobs or retained work; cache protected", "BUSY"
            )
            if a.apply:
                return c.rpc(n, "env_drop", key=a.target)
            return dict(preview=c.rpc(n, "env_cache")[a.target])
    need(op == "sync", "unknown environment operation")
    return prepare(n, select(n, freeze(P.cwd(), a, a.env, {}), a.require, budget(a.budget)))
