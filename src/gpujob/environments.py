"""Resolve the invoking shell once. Workers consume the frozen descriptor, never their own login state."""
import os, re, shutil, sys, shlex
from pathlib import Path as P
import config as c
import agentops
import envscan
import requirements
import selection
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
    if (
        path
        and P(path).resolve() == P(sys.executable).resolve()
        and not path.startswith("/usr/bin/")
    ):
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


def freeze(root, a, requested, opts, launch=None, cmd=None):
    mode = a.env_mode or opts.get("env_mode", "auto")
    if getattr(a, "env", None) and not a.env_mode:
        mode = "auto"
    need(mode in ("auto", "pack", "rebuild", "docker", "mapped"), "unknown environment mode")
    forced = mode in ("pack", "rebuild", "docker")
    need(
        not (requested and forced),
        "choose either an existing environment or an explicit preparation mode",
        "ENV",
    )
    try:
        py, where = activation()
    except Problem:
        if not requested or forced:
            raise
        py, where = "/usr/bin/python3", "source activation unavailable"
    entry = (
        opts.get("_script")
        or getattr(a, "entry", None)
        or ("argv-" + digest(cmd)[:16] if cmd else "*")
    )
    script = opts.get("_script")
    if cmd and not script:
        script = next((arg.replace("{code}/", "") for arg in cmd[:3] if arg.endswith(".py")), None)
    launcher = cmd[0] if launch == "argv" and cmd else launch
    module = None
    if (
        launcher in ("python", "python3", "{python}")
        and launch == "argv"
        and cmd
        and "-m" in cmd[:4]
    ):
        index = cmd.index("-m")
        if index + 1 < len(cmd) and index < 4 and all(s.startswith("-") for s in cmd[1:index]):
            module = cmd[index + 1]
    contract = requirements.analyze(root, script, opts, launcher, module)
    strict = getattr(a, "strict_env", False) or opts.get("strict_env", False)
    need(type(strict) is bool, "strict_env must be a boolean")
    if forced:
        src = agentops.inspect_python(py)
        pins0, lock_id = pins(root)
        need(
            not contract["notes"] and (lock_id or not contract["files"] or mode == "pack"),
            "preparation requires a supported exact requirements.lock or an existing environment",
            "LOCK",
        )
    else:
        try:
            src = envscan.probe(py, contract["keys"])
        except Problem as exc:
            # In a user namespace root-owned system files can appear as
            # overflow UIDs. Skip that optional source probe, never trust the
            # alternate owner. The selected target must still pass its probe.
            optional_system = (
                where == "default"
                and py in (envscan.SYSTEM, "/bin/python3")
                and exc.code == "ENV_PERMISSION_DENIED"
            )
            if strict or not (requested or optional_system):
                raise
            src = dict(
                exe=py,
                python="unknown",
                arch="unknown",
                packages={},
                modules=[],
                fingerprint="unavailable",
                torch_cuda=None,
                error=str(exc),
            )
        pins0, lock_id = {}, None
    current = "command" if getattr(a, "env", None) else "project" if requested else where
    return dict(
        mode=mode,
        source=src,
        origin=current,
        requested=requested,
        aliases=c.registry("env"),
        root=str(root),
        entry=entry,
        contract=contract,
        entry_hash=digest(contract),
        project_hash=digest(contract["files"]),
        strict=strict,
        allow_prepare=getattr(a, "allow_prepare", False),
        pins=pins0,
        lock=lock_id,
        wheels=str(P(a.wheelhouse or root / "gpujob-wheels").absolute()),
        image=a.image or opts.get("image"),
        builders=c.registry("builders"),
    )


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
        folder, items = package_source(src, limits)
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
    if f["mode"] in ("mapped", "auto"):
        return selection.native(n, f)
    key = n["name"]
    builder = f["builders"].get(key, {}).get("python", "/usr/bin/python3")
    base = c.rpc(n, "env_inspect", python=builder)
    local = key == c.settings()["local"]
    notes = dict(
        source=brief(f["source"]),
        target=brief(base),
        origin=f["origin"],
        mode=f["mode"],
        download_bytes=0,
        network=False,
        changes_existing=False,
        requires_choice=False,
        level="UNKNOWN",
        platform_changed=f["source"]["arch"] != base["arch"],
    )
    recipe, folder = recipe_for(n, f, base, requires, limits)
    ident = digest(recipe)
    z = c.rpc(n, "env_lookup", key=ident, recipe=recipe)
    directory = P(n["volume"]["work"]) / "managed-envs" / ident
    return dict(
        notes,
        method=recipe["method"],
        python=z.get(
            "python", "python" if recipe["method"] == "docker" else str(directory / "bin/python")
        ),
        fingerprint=ident,
        ready=z["ready"],
        cache_hit=z["ready"],
        location=str(directory),
        upload_bytes=0 if z["ready"] or local else sum(v[0] for v in recipe["payload"].values()),
        peak=0 if z["ready"] else recipe["peak"],
        recipe=recipe,
        folder=folder,
        image=z.get("image"),
        requires_authorization=not z["ready"] and not f["allow_prepare"],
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
            return dict(
                summary(ctx),
                ready=True,
                requires_authorization=False,
                cache_hit=True,
                upload_bytes=0,
            )
        tx = c.transfer(n, P(ctx["folder"]), P(step["upload"]), recipe["payload"], True)
        z = c.rpc(n, "env_build", **kw)
        return dict(
            summary(ctx),
            ready=True,
            requires_authorization=False,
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


def save(alias, target, src, replace, expected=None):
    key, _, py = target.partition(":")
    key = c.node_key(key)
    need(key in c.nodes() and py.startswith("/"), "expected NODE:/absolute/python", "ENV")
    local = c.settings()["local"]
    if alias.startswith("/"):
        src = alias
        alias = P(alias).parent.parent.name
    file = c.CFG / "env" / (c.name(alias) + ".toml")
    before = c.toml(file) if file.exists() else {}
    need(expected is None or before == expected, "mapping changed", "CONFLICT")
    obj = before.copy()
    obj.setdefault(local, src or activation()[0])
    need(replace or key not in obj or obj[key] == py, "mapping exists; pass --replace", "CONFLICT")
    if src:
        need(
            replace or local not in before or before[local] == src,
            "local mapping exists; pass --replace",
            "CONFLICT",
        )
        obj[local] = src
    obj[key] = py
    ns = c.nodes()
    verified = {k: brief(c.rpc(ns[k], "env_inspect", python=obj[k])) for k in sorted({local, key})}
    with lock(c.CFG / "env.lock", True):
        need((c.toml(file) if file.exists() else {}) == before, "mapping changed", "CONFLICT")
        c.save_toml(file, obj, True)
    return dict(name=alias, validated=verified)


def choice_path(node, entry):
    from project import resolve

    base, opts, _, _ = resolve(entry, [] if entry else ["python"])
    return selection.memory_file(dict(root=str(base)), node, opts.get("_script") or entry or "*")


def remembered(node, entry):
    path = choice_path(c.nodes()[node], entry)
    return selection.read(safe(path)) if path.exists() else {}


def operate(a):
    from project import resolve

    op = a.op
    key = c.node_key(a.name)
    n = c.nodes()[key]
    if op in ("list", "discover", "refresh"):
        return selection.inventory(n, refresh=op != "list", persist=True)
    if op == "root":
        need(a.target, "env root NODE /absolute/envs")
        p = c.rpc(n, "env_root", path=a.target)["path"]
        roots = c.registry("env-roots").get(key, {}).get("paths", [])
        if p not in roots:
            roots.append(p)
        need(len(roots) <= 16, "at most 16 environment roots")
        c.save_toml(c.CFG / "env-roots" / (key + ".toml"), dict(paths=roots), True)
        return dict(node=key, roots=roots)
    if op == "forget":
        path = choice_path(n, a.entry)
        with lock(c.CFG / "env.lock", True):
            if not path.exists():
                return dict(forgotten=False)
            if hasattr(a, "expected"):
                need(selection.read(safe(path)) == a.expected, "choice changed", "CONFLICT")
            safe(path).unlink()
        return dict(forgotten=True)
    if op in ("info", "remember"):
        need(a.target, "provide NODE and ENV")
    root, opts, cmd, launch = (
        resolve(a.entry, [] if a.entry else ["python"])
        if op != "info"
        else (P.cwd(), {}, None, None)
    )
    if op == "info":
        root = c.CFG
    a.env = a.target or a.env
    f = freeze(
        root,
        a,
        a.env or opts.get("env"),
        opts,
        launch if a.entry else None,
        cmd if a.entry else None,
    )
    f["compare"] = op in ("match", "diff", "info")
    ctx = select(n, f, opts.get("requires", []), budget(a.budget))
    result = dict(node=key, **summary(ctx))
    if op == "info" and ctx.get("ready") and ctx.get("probe_keys"):
        selection.record_probe(n, ctx)
    if op == "remember":
        result["saved"] = selection.remember(
            n, f, ctx, "entry" if a.entry else "project", getattr(a, "expected", None)
        )
    return result


def cli(a):
    op = a.op
    if op in ("list", "discover", "refresh", "root", "info", "match", "diff", "remember", "forget"):
        return operate(a)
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
        with lock(c.CFG / "env.lock", True):
            obj = c.toml(file)
            need(obj == getattr(a, "expected", obj), "mapping changed", "CONFLICT")
            need(a.target in obj, "env unmap NAME NODE", "MISSING")
            del obj[a.target]
            if obj:
                c.save_toml(file, obj, True)
            else:
                file.unlink()
            return obj
    if op == "check":
        return {
            k: brief(c.rpc(c.nodes()[k], "env_inspect", python=v))
            for k, v in c.registry("env")[c.name(a.name)].items()
        }
    if op == "cache" and not a.name:
        return {k: c.rpc(n, "env_cache") for k, n in c.nodes().items()}
    a.name = c.node_key(a.name)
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
    ctx = select(n, freeze(P.cwd(), a, a.env, {}), a.require, budget(a.budget))
    if not a.apply:
        return dict(node=n["name"], preview=True, **summary(ctx))
    if not a.json:
        print("Preparing", n["name"], summary(ctx), flush=True)
    return prepare(n, ctx)
