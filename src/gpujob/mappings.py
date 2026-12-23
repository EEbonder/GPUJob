"""Bind roots once. Pin individual file contents before accepting a job."""
import os, sys, re, json, ast, itertools
from pathlib import Path as P
import config as c
from worker import need, safe, rel, stamp, digest, walk, copy, lock, check_mount, signature, encoded


def wizard(node=None):
    need(sys.stdin.isatty(), "provide NAME SOURCE NODE:DEST", "MISSING")
    name = input("Name: ").strip()
    src = input("Local directory: ").strip()
    node = node or input("Node: ").strip()
    return add(name, src, [node + ":" + input("Peer directory: ").strip()])


def add(name, src, targets, expected=None):
    name = c.name(name)
    need(src and targets, "map add NAME SOURCE NODE:DEST", "MISSING")
    file = c.CFG / "maps" / (name + ".toml")
    ns = c.nodes()
    local = c.settings()["local"]
    checked = {}
    for item in [local + ":" + src, *targets]:
        node, sep, path = item.partition(":")
        need(sep and node in ns and path.startswith("/"), "unknown node or relative root " + node)
        from project import sensitive

        need(not sensitive(path), "protected root", "PATH")
        loc = c.rpc(ns[node], "map_root", path=path)
        need(
            node not in checked or loc == checked[node], "different binding for " + node, "CONFLICT"
        )
        checked[node] = loc
    with lock(c.CFG / "maps.lock", True):
        maps = c.registry("maps")
        x = maps.get(name, {})
        need(expected is None or x == expected, "mapping changed", "CONFLICT")
        for node, loc in checked.items():
            need(c.nodes().get(node) == ns[node], "node changed", "CONFLICT")
            need(node not in x or loc == x[node], "different binding for " + node, "CONFLICT")
            for other, locations in maps.items():
                if name != other and node in locations:
                    need(
                        loc["path"] != locations[node]["path"],
                        "duplicate root " + other,
                        "CONFLICT",
                    )
            x[node] = loc
        c.save_toml(file, x, True)
    return x


def lines(file, base=None):
    file = safe(P(os.path.abspath(file)))
    need(file.stat().st_size <= 64 * 2**20, "manifest metadata exceeds 64 MiB", "BUDGET")
    with file.open(encoding="utf8") as f:
        if file.suffix == ".json":
            doc = json.load(f)
            rows = (
                doc
                if isinstance(doc, list)
                else (dict(path=k, size=v[0], sha256=v[1]) for k, v in doc.items())
            )
        else:
            rows = (
                json.loads(l) if l.strip().startswith(("{", '"')) else l.strip()
                for l in f
                if l.strip()
            )
        for i, r in enumerate(rows):
            need(i < 1000000, "too many references", "BUDGET")
            if isinstance(r, str):
                r = dict(path=r)
            path = r["path"]
            need(".." not in P(path).parts, "manifest path traversal", "PATH")
            p = P(path) if P(path).is_absolute() else (base or file.parent) / rel(path)
            yield p, r


def batches(items, n=2048):
    it = iter(items.items())
    while True:
        batch = dict(itertools.islice(it, n))
        if not batch:
            break
        yield batch


def compare(node, loc, items):
    states = {}
    for batch in batches(items):
        states.update(c.rpc(node, "map_batch", location=loc, items=batch))
    need(states.keys() == items.keys(), "incomplete verification response", "LINK")
    return states


def manage(a):
    maps = c.registry("maps")
    if a.op == "list":
        return maps
    if a.op == "add":
        if not a.name and not a.json:
            return wizard()
        return add(a.name, a.source, a.dest)
    name = c.name(a.name)
    x = maps[name]
    need(x == getattr(a, "expected", x), "mapping changed", "CONFLICT")
    key = a.node
    need(key in x and key != c.settings()["local"], "choose mapped --node", "MISSING")
    if a.op == "remove":
        with lock(c.CFG / "maps.lock", True):
            import cluster

            need(not cluster.active(key), "jobs may reference this mapping", "BUSY")
            file = c.CFG / "maps" / (name + ".toml")
            x = c.toml(file)
            need(x == getattr(a, "expected", maps[name]), "mapping changed", "CONFLICT")
            del x[key]
            if len(x) > 1:
                c.save_toml(file, x, True)
            else:
                file.unlink()
        return dict(unregistered=key, data_retained=True)
    base = x[c.settings()["local"]]
    root = P(base["path"])
    n = c.nodes()[key]
    check_mount(root, base["mount"])
    c.rpc(n, "resource_probe", resource=x[key])
    if not a.sample and not a.manifest:
        return dict(mode="path", equivalence="unknown", root=x[key]["path"])
    if a.manifest:
        items = lines(a.manifest, root)
    else:
        need(0 < a.sample <= 1000, "sample must be 1..1000")
        items = ((p, {}) for p in itertools.islice(walk(root), a.sample))
    data = {}
    for p, row in items:
        k = rel(str(safe(p).relative_to(root)))
        v = stamp(p)
        check_pin(v, row, k)
        data[k] = v
    need(data, "empty manifest")
    states = compare(n, x[key], data)
    return dict(
        mode="manifest" if a.manifest else "sample",
        count=len(states),
        matched=sum(v == "hit" for v in states.values()),
        differences={k: v for k, v in states.items() if v != "hit"},
    )


def check_pin(v, row, k):
    need(
        row.get("size", v[0]) == v[0] and row.get("sha256", v[1]) == v[1],
        "frozen input differs " + k,
        "CHECKSUM",
    )


def match(p, maps, local):
    hits = [
        (len(P(x[local]["path"]).parts), name)
        for name, x in maps.items()
        if local in x and P(x[local]["path"]) in p.parents
    ]
    return max(hits)[1] if hits else None


def budget(items):
    limits = {"data": 64, "model": 32, "code": 128, "env": 256}
    for item in items:
        k, v = item.split("=", 1)
        c.name(k)
        need(int(v) >= 0, "negative transfer budget")
        limits[k] = int(v)
    return limits


def enforce(sizes, limits):
    for k, size in sizes.items():
        limit = limits.get(k, limits["data"])
        need(
            size <= limit * 2**20,
            f"{k}: {size} bytes > {limit} MiB; map add or narrow --manifest or pass --budget {k}={(size+2**20-1)//2**20}",
            "BUDGET",
        )


def collect(root, opts, spec, a, source):
    maps = c.registry("maps")
    local = c.settings()["local"]
    cwd = root / spec["cwd"]
    inputs = {}
    roots = {}
    aliases = {}
    configs = {}
    hard = {}
    limits = budget(a.budget)
    w = c.work()
    unmapped = {}
    from project import sensitive

    def record(p, row=None):
        need(".." not in p.parts, "input traversal", "PATH")
        k = str(p)
        if k not in inputs:
            safe(p)
            need(
                len(p.parts) >= 4
                and not sensitive(k)
                and p != w
                and w not in p.parents
                and c.CFG not in p.parents,
                "protected input",
                "PATH",
            )
            name = match(p, maps, local)
            typ = (
                "model"
                if p.suffix.lower() in (".pt", ".pth", ".bin", ".safetensors", ".ckpt", ".onnx")
                else "data"
            )
            if name and name not in roots:
                loc = maps[name][local]
                check_mount(P(loc["path"]), loc["mount"])
                roots[name] = maps[name]
            if name:
                base = P(roots[name][local]["path"])
                for parent in p.parents:
                    if parent == base:
                        break
                    need(not os.path.ismount(parent), "nested input mount", "MOUNT")
            need(len(inputs) < 150000, "input manifest too large", "BUDGET")
            if spec.get("target") not in (local, "auto") and (
                not name or spec["target"] not in maps[name]
            ):
                unmapped[typ] = unmapped.get(typ, 0) + signature(p)[2]
                enforce(unmapped, limits)
            inputs[k] = dict(content=stamp(p), name=name, kind=typ)
        check_pin(inputs[k]["content"], row or {}, k)

    def auto(value, origin, explicit=False):
        if not isinstance(value, str) or not value or "\n" in value or len(value) > 4096:
            return
        p = P(value)
        if not p.is_absolute():
            p = cwd / p
        if str(p) == str(root) or (root in p.parents and str(p.relative_to(root)) in source):
            return
        mapped = match(p, maps, local) or any(
            P(x[local]["path"]) == p for x in maps.values() if local in x
        )
        if not explicit and not mapped:
            return
        need(
            not p.is_dir(),
            "directory input needs explicit --input TREE or --manifest and GPUJOB_PATHS: " + origin,
            "VIEW",
        )
        record(p)
        aliases[value] = str(p)

    for token in a.input:
        p = P(os.path.abspath(token))
        need(
            not sensitive(str(p))
            and len(p.parts) >= 4
            and p != P.home()
            and p != w
            and w not in p.parents
            and p not in w.parents,
            "unsafe input root",
            "PATH",
        )
        for f in walk(p):
            record(f)
        if p.is_file():
            aliases[token] = str(p)
    for item in a.manifest:
        key, sep, path = item.partition("=")
        base = P(maps[key][local]["path"]) if sep else None
        for p, row in lines(path if sep else item, base):
            record(p, row)
    for k, v in spec["env"].items():
        auto(v, k, bool(re.search(r"(_FILE|_PATH)$", k) and v.startswith("/")))
    for k in a.path_env:
        import preferences

        preferences.variable(k, os.environ.get(k, ""), spec.get("resources", {}))
        need(k not in spec.get("literal_vars", {}), "duplicate variable", "VARIABLE")
        need(
            re.fullmatch("[A-Z][A-Z0-9_]*", k)
            and k in os.environ
            and not sensitive(k)
            and not k.startswith(("CUDA", "GPUJOB", "MASTER", "LD_")),
            "invalid path environment",
        )
        spec["env"][k] = os.environ[k]
        auto(os.environ[k], k, True)
    argv = spec["argv"]
    for i, arg in enumerate(argv):
        if not i and arg.startswith("/"):
            continue
        flag, sep, value = arg.partition("=") if arg.startswith("--") else ("", "", arg)
        if not sep:
            flag = argv[i - 1] if i else ""
        if not value or value.startswith(("-", "{")):
            continue
        if flag in ("--config", "--cfg") and value.endswith(".json"):
            p = safe(cwd / value)
            k = str(p.relative_to(root))
            need(k in source and p.stat().st_size < 2**20, "JSON config must be in the snapshot")
            obj = json.loads(p.read_text())

            def visit(x):
                if isinstance(x, dict):
                    for h, v in x.items():
                        need(not sensitive(h), "credential field in config", "PATH")
                        visit(v)
                elif isinstance(x, list):
                    for v in x:
                        visit(v)
                elif isinstance(x, str):
                    auto(x, k)

            visit(obj)
            configs[value] = k
        else:
            explicit = flag in (
                "--data",
                "--dataset",
                "--input",
                "--image",
                "--weights",
                "--model",
                "--checkpoint",
                "--vocab",
                "--file",
                "--features",
            ) and (value.startswith(("/", "./")) or (cwd / value).exists())
            auto(
                value,
                flag,
                explicit
                or (value.startswith("/") and P(value).is_file() and root not in P(value).parents),
            )
    script = opts.get("_script")
    if script and script.endswith(".py") and (root / script).stat().st_size <= 2**20:
        try:
            tree = ast.parse((root / script).read_bytes())
        except SyntaxError:
            tree = None
        if tree:
            for x in ast.walk(tree):
                if (
                    isinstance(x, ast.Call)
                    and getattr(x.func, "id", "") in ("open", "Path")
                    and x.args
                ):
                    val = getattr(x.args[0], "value", None)
                    if isinstance(val, str) and val.startswith("/") and match(P(val), maps, local):
                        record(P(val))
                        hard[val] = script + ":" + str(x.lineno)
    need(len(encoded(inputs)) <= 64 * 2**20, "input metadata over 64 MiB", "BUDGET")
    return dict(
        inputs=inputs,
        maps=roots,
        local=local,
        aliases=aliases,
        configs=configs,
        hard=hard,
        limits=limits,
    )


def resolve(data, node, spec):
    req = data["routing"]
    key = node["name"]
    local = req["local"]
    direct = {}
    private = {}
    states = {}
    sources = {}
    groups = {}
    verified = {}
    sizes = {}
    target_keys = {}
    for src, x in req["inputs"].items():
        name = x["name"]
        mapping = req["maps"].get(name, {})
        if key == local:
            direct[src] = src
        elif key in mapping:
            sub = rel(str(P(src).relative_to(mapping[local]["path"])))
            dst = str(P(mapping[key]["path"]) / sub)
            need(dst not in target_keys, "colliding target " + dst, "CONFLICT")
            target_keys[dst] = src
            groups.setdefault(name, {})[sub] = x["content"]
        else:
            states[src] = "unmapped"
    for name, files in groups.items():
        loc = req["maps"][name][key]
        matched = {}
        for sub, state in compare(node, loc, files).items():
            dst = str(P(loc["path"]) / sub)
            src = target_keys[dst]
            if state == "hit":
                direct[src] = dst
                matched[sub] = files[sub]
            else:
                states[src] = state
        if matched:
            verified[name] = dict(loc, files=matched, version=digest(matched))
    for src, state in states.items():
        x = req["inputs"][src]
        bucket = x["name"] if x["name"] in req["limits"] else x["kind"]
        sizes[bucket] = sizes.get(bucket, 0) + x["content"][0]
        dest = ".gpujob-inputs/extra/" + digest(src)[:24] + "/" + P(src).name
        private[src] = "{code}/" + dest
        sources[dest] = [src, x["content"]]
    enforce(sizes, req["limits"])
    paths = {**direct, **private}
    hard = {p: paths[p] for p in req["hard"] if paths[p] != p}
    if hard and not spec.get("environment", {}).get("method") == "docker":
        need(
            spec["python"].startswith("/usr/") and not data["count"],
            "hard-coded path at "
            + next(iter(req["hard"].values()))
            + " needs an input argument or container",
            "VIEW",
        )
        need(
            len(hard) <= 128 and c.rpc(node, "map_view")["available"],
            "hard-coded path at "
            + next(iter(req["hard"].values()))
            + " needs read-only mounts or an input argument",
            "VIEW",
        )
    aliases = {k: paths[v] for k, v in req["aliases"].items()}

    def translate(x):
        if x in req["configs"]:
            return "{tmp}/.gpujob-configs/" + digest(x) + ".json"
        if x.startswith("--") and "=" in x:
            flag, v = x.split("=", 1)
            return flag + "=" + translate(v)
        return aliases.get(x, x)

    spec.update(
        argv=[translate(x) for x in spec["argv"]],
        env={k: translate(v) for k, v in spec["env"].items()},
        route=dict(
            paths=paths, aliases=aliases, configs=req["configs"], hard=hard, verified=verified
        ),
    )
    direct_bytes = sum(req["inputs"][k]["content"][0] for k in direct)
    totals = dict(
        dependencies=len(paths),
        dependency_bytes=direct_bytes + sum(sizes.values()),
        direct_files=len(direct),
        direct_bytes=direct_bytes,
        direct_upload_bytes=0,
        direct_copy_bytes=0,
        staged_files=len(private),
        staged_bytes=sum(sizes.values()),
        by_budget=sizes,
        missing=list(states.values()).count("missing"),
        conflicts=list(states.values()).count("conflict"),
        unmapped=list(states.values()).count("unmapped"),
        data_bytes=sum(
            req["inputs"][k]["content"][0] for k in private if req["inputs"][k]["kind"] == "data"
        ),
        model_bytes=sum(
            req["inputs"][k]["content"][0] for k in private if req["inputs"][k]["kind"] == "model"
        ),
    )
    totals["resolved_by"] = "sha256" if paths else "none"
    spec["transfer_plan"] = totals
    return sources


def freeze_extra(d, p, sources):
    for k, (src, v) in sources.items():
        target = d / "files" / rel(k)
        need(k not in p["files"], "input collision")
        if not target.exists():
            copy(P(src), target)
        need(stamp(target) == v, "source version changed: " + src, "CHANGED")
        p["files"][k] = v
