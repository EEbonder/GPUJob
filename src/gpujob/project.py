"""Direct scripts, argv and named tasks use the same manifest."""
import environments
import preferences
import mappings
import fnmatch, shutil
import os
import re
import shlex
import time
from pathlib import Path as P
from worker import digest, mount, stamp, Problem, declared, need, read, rel, safe, signature, walk
from config import ROOT, CFG, name, nodes, registry, resource, rpc, settings, toml, work

SKIP = {
    ".git",
    ".hg",
    ".venv",
    "gpujob-wheels",
    ".gpujob-inputs",
    "venv",
    "envs",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "wandb",
    "outputs",
    "checkpoints",
    "logs",
    ".pytest_cache",
    ".cache",
    "runs",
    ".mypy_cache",
    "datasets",
    "data",
}
DENY = {
    ".git",
    ".ssh",
    ".aws",
    ".gnupg",
    ".codex",
    ".agents",
    ".kube",
    "credentials",
    "auth.json",
    ".netrc",
    "id_rsa",
    "id_ed25519",
    ".partial",
}
EXT = (
    ".pth",
    ".whl",
    ".pt",
    ".ckpt",
    ".bin",
    ".onnx",
    ".safetensors",
    ".pyc",
    ".so",
    ".log",
    ".zip",
    ".tar",
    ".gz",
)


def sensitive(k):
    return any(
        x.lower() in DENY
        or x.lower().startswith(".env")
        or x.lower().endswith((".pem", ".key", ".p12"))
        or re.search(r"(^|[._-])(secrets?|tokens?|password|credentials?)($|[._-])", x, re.I)
        for x in P(k).parts
    )


def targets(expr):
    n, sep, s = expr.partition(":")
    need(sep and n in [*nodes(), "auto"], "expected NODE:cpu, NODE:0,2, NODE:auto:N or auto:N")
    if s == "cpu" and n != "auto":
        return n, 0, []
    if n == "auto" or s.startswith("auto:"):
        a = s if n == "auto" else s[5:]
        need(re.fullmatch("[1-9][0-9]{0,2}", a), "invalid count")
        return n, int(a), None
    cards = []
    for part in s.split(","):
        need(re.fullmatch("[0-9]{1,3}(-[0-9]{1,3})?", part), "invalid card specification")
        ends = list(map(int, part.split("-")))
        need(ends[0] <= ends[-1], "reversed GPU range")
        cards.extend(range(ends[0], ends[-1] + 1))
    need(len(cards) == len(set(cards)), "duplicate GPU IDs")
    return n, len(cards), cards


def locate(entry):
    cwd = P.cwd()
    configs = registry("projects")
    profile = None
    boundary = cwd
    for d in (cwd, *cwd.parents):
        matches = [x for x in configs.values() if P(x["source"]) == d]
        need(len(matches) <= 1, "multiple external registrations")
        if matches:
            profile = matches[0]
            root = d
            break
        direct = [x for x in [d / "gpujob.toml", d / ".gpujob.toml"] if x.is_file()]
        if direct:
            need(len(direct) == 1, "choose a single gpujob.toml")
            profile = toml(direct[0])
            root = d
            break
        if (d / ".git").exists():
            boundary = d
            break
    known = profile is not None or (boundary / ".git").exists()
    if profile is None:
        root = boundary
        profile = {}
    if (
        entry
        and "/" in entry
        and entry.split("/")[0] in configs
        and not (cwd / entry).exists()
        and not entry.endswith((".py", ".sh"))
    ):
        key, entry = entry.split("/", 1)
        profile = configs[key]
        root = P(profile["source"])
        known = True
    return root, profile, entry, known


def resolve(entry, argv):
    cwd = P.cwd()
    root, profile, entry, _ = locate(entry)
    need(
        safe(root).is_dir() and root != P.home() and len(root.parts) >= 3,
        "choose a project directory",
    )
    managed = [ROOT / x for x in ("app", "bin", "backups", "logs", "runtime")] if ROOT else []
    for private in (
        *managed,
        CFG,
        work(),
        P.home() / ".ssh",
        P.home() / ".codex",
        P.home() / ".config",
    ):
        need(
            root != private and root not in private.parents and private not in root.parents,
            "project overlaps private state",
            "PATH",
        )
    tasks = profile.get("tasks", {})
    opt = {k: v for k, v in profile.items() if k not in ("tasks", "scripts", "source")}
    layer = {}
    if not entry and argv:
        opt.setdefault("cwd", str(cwd.relative_to(root)))
        launch = "argv"
        cmd = argv
    else:
        if not entry:
            entry = profile.get("default") or (next(iter(tasks)) if len(tasks) == 1 else None)
        need(entry, "provide a script, a named task, or -- COMMAND")
        if entry in tasks and not entry.endswith((".py", ".sh")):
            layer = tasks[entry]
            opt.update(layer)
            cmd = opt["command"] + argv
            launch = opt.get("launcher", "argv")
        else:
            p = (cwd / entry).absolute()
            need(
                root in p.parents and safe(p).is_file(),
                "script not found in project: " + entry,
                "PATH",
            )
            k = rel(str(p.relative_to(root)))
            layer = profile.get("scripts", {}).get(k, {})
            opt.update(layer)
            launch = opt.get("launcher", {"py": "python", "sh": "bash"}.get(p.suffix[1:], "argv"))
            opt.setdefault("cwd", str(cwd.relative_to(root)))
            script = os.path.relpath(p, root / opt["cwd"])
            cmd = ([script] if launch != "argv" else ["./" + script]) + argv
            opt["_script"] = k
    need(
        isinstance(cmd, list) and cmd and all(isinstance(v, str) and "\0" not in v for v in cmd),
        "expected command array",
    )
    need(
        not re.search(r"(?i)--(password|api[-_]key|token|secret)(?:=| |$)", " ".join(cmd)),
        "do not pass credentials",
    )
    opt["_profile"], opt["_entry"] = profile, layer
    return root, opt, cmd, launch


def patterns(root):
    p = root / ".gpujobignore"
    if not p.is_file():
        return []
    return [
        x.strip().strip("/")
        for x in safe(p).read_text().splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    ]


def discover(root, outputs, include, only, exclude=(), protected=()):
    ignore = patterns(root) + list(exclude)
    selected = {}
    extras = set()
    warnings = []
    executables = []

    def visit(k, explicit=False):
        rel(k)
        p = root / k
        if any(bound == p or bound in p.parents for bound in protected):
            need(not explicit, "use --input for mapped data", "RESOURCE")
            return
        if sensitive(k):
            need(not explicit, "private files cannot be included: " + k, "PATH")
            return
        if declared(k, outputs):
            need(not explicit, "overlapping include/output: " + k, "PATH")
            return
        if not explicit and (
            p.name in SKIP
            or p.name.startswith((".gpujob-partial-", ".gpujob-live"))
            or p.name.endswith(EXT)
            or any(fnmatch.fnmatchcase(k if "/" in pat else p.name, pat) for pat in ignore)
        ):
            return
        if p.is_symlink():
            need(not explicit, "explicit link: include the real file instead", "PATH")
            warnings.append("skipped symlink " + k + "; map it as a resource")
            return
        need(p.exists(), "missing file " + k, "MISSING")
        if p.is_dir():
            need(not os.path.ismount(str(p)), "mount in project: " + k, "PATH")
            for f in sorted(p.iterdir()):
                visit(str(f.relative_to(root)), explicit)
            return
        st = signature(p)
        need(
            explicit or st[2] <= 256 * 2**20,
            "large file " + k + "; ignore it or pass --include " + shlex.quote(k),
            "LARGE",
        )
        selected[k] = st
        if explicit:
            extras.add(k)
        if os.access(str(p), os.X_OK):
            executables.append(k)
        if p.suffix in (".py", ".sh") and st[2] < 2**20:
            for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
                if "CUDA_VISIBLE_DEVICES" in line:
                    warnings.append(
                        "%s:%d check logical GPU numbering (CUDA_VISIBLE_DEVICES)" % (k, i)
                    )
                    break

    if only:
        for item in only:
            visit(rel(item))
    else:
        for p in sorted(root.iterdir()):
            visit(p.name)
    for k in include:
        visit(rel(k), True)
    need(len(selected) <= 100000, "too many source files; use .gpujobignore and resources")
    return selected, extras, sorted(set(executables)), warnings


def build(a):
    root, opts, cmd, launch = resolve(a.entry, a.extra)
    need(not opts.get("review"), opts.get("review", ""), "REVIEW")
    if a.launcher:
        launch = a.launcher
    options = preferences.effective(
        preferences.load(), root, opts["_profile"], opts["_entry"], a.busy
    )
    busy = options["on_busy"]
    need(launch in ("argv", "python", "torchrun", "bash"), "invalid launcher")
    need(not a.launcher or a.entry, "use --launcher with a script or named task")
    expr = a.on or opts.get("on", settings()["local"] + ":cpu")
    import config

    host, sep, rest = expr.partition(":")
    if sep:
        expr = config.node_key(host) + ":" + rest
    node, count, exact = targets(expr)
    need(launch != "torchrun" or count > 0, "torchrun needs GPUs")
    outputs = a.out or opts.get("outputs", ["outputs"])
    need(
        isinstance(outputs, list) and outputs and len(outputs) == len(set(outputs)),
        "outputs must be a non-empty list",
    )
    dests = {}
    for i, raw in enumerate(outputs):
        dest = safe(root / P(raw))
        need(not dest.exists() or dest.is_dir(), "output must be a directory")
        need(not sensitive(str(dest)), "unsafe destination")
        need(
            dest != root and dest not in root.parents and len(dest.parts) >= 3,
            "unsafe destination",
        )
        need(
            not any(
                dest == P(v["path"]) or P(v["path"]) in dest.parents or dest in P(v["path"]).parents
                for v in dests.values()
            ),
            "overlapping outputs",
        )
        k = (
            rel(str(dest.relative_to(root)))
            if root in dest.parents
            else "gpujob-external-" + str(i)
        )
        need(k not in dests, "output collision")
        dests[k] = dict(path=str(dest), mount=mount(dest))
    outputs = list(dests)
    for k in outputs:
        need(not sensitive(rel(k)) and k != ".git" and not k.startswith(".git/"), "unsafe output")
        if (root / k).exists():
            need(safe(root / k).is_dir(), "choose an output directory")
    include = a.include + opts.get("include", [])
    need(
        all(not declared(k, [d for d in outputs if d != k]) for k in outputs), "overlapping outputs"
    )
    protected = {
        P(x[settings()["local"]]["path"])
        for x in registry("maps").values()
        if settings()["local"] in x
    }
    protected.update(
        P(x["locations"][settings()["local"]]["path"])
        for x in registry("resources").values()
        if settings()["local"] in x["locations"]
    )
    for dst in dests.values():
        path = P(dst["path"])
        for block in [
            *protected,
            CFG,
            work(),
            P.home() / ".ssh",
            P.home() / ".config",
            P.home() / ".codex",
            *([ROOT] if ROOT else []),
        ]:
            need(
                path != block and block not in path.parents and path not in block.parents,
                "protected output " + str(path),
                "PATH",
            )
    source, extras, exe, warnings = discover(
        root, outputs, include, opts.get("only"), a.exclude, protected
    )
    need(
        not opts.get("_script") or opts["_script"] in source, "script excluded, pass --include PATH"
    )
    if opts.get("migration_note"):
        warnings.append(opts["migration_note"])
    env = a.env or opts.get("env", "system")
    external = {}
    pins = {}
    for alias, x in opts.get("inputs", {}).items():
        name(alias)
        src = safe(P(x["path"]))
        need(
            len(src.parts) >= 4
            and src != P.home()
            and not sensitive(str(src))
            and src != work()
            and work() not in src.parents,
            "protected input",
            "PATH",
        )
        expected = read(safe(P(x["checksums"]))) if "checksums" in x else {}
        paths = [src / rel(k) for k in expected] if expected and src.is_dir() else list(walk(src))
        need(paths, "empty input " + alias)
        for f in paths:
            k = str(f.relative_to(src)) if f != src else ""
            need(not sensitive(k), "private input " + k, "PATH")
            dst = str(P(".gpujob-inputs") / alias / k)
            need(dst not in source, "input overlaps code")
            source[dst] = signature(f)
            external[dst] = str(f)
            if expected:
                pins[dst] = expected[k]
            extras.add(dst)

    bindings = opts.get("resources", {})
    for k in bindings:
        preferences.variable(k)
    literals = {k for k, src in options["var_sources"].items() if src == "override"}
    variables = {k: v for k, v in options["vars"].items() if k not in literals}
    wd = opts.get("cwd", ".")
    need(wd == "." or any(k.startswith(rel(wd) + "/") for k in source), "cwd not in source tree")
    required = [rel(k) for k in opts.get("required", [])]
    streams = opts.get("checkpoint_streams", {})
    markers = opts.get("publish", [])
    need(
        isinstance(streams, dict)
        and all(name(k) and type(v) is int and v > 0 for k, v in streams.items()),
        "invalid checkpoint_streams",
    )
    need(isinstance(markers, list) and all(rel(k) for k in markers), "invalid publish")
    spec = dict(
        checkpoint_streams=streams,
        publish=markers,
        argv=cmd,
        launcher=launch,
        env=variables,
        literal_vars={k: options["vars"][k] for k in sorted(literals)},
        resources={},
        outputs=outputs,
        destinations=dests,
        source_mount=mount(root),
        executable=exe,
        strict=a.verify == "strict",
        cwd=wd,
        input_names=list(opts.get("inputs", {})),
        required=required,
        reserve=max(int(settings()["reserve_gib"]), int(opts.get("reserve_gib", 0))) * 2**30,
        peak=int(opts.get("peak_mib", 512)) * 2**20,
        timeout=options["timeout"],
        cacheable=[k for k in source if k not in extras and source[k][2] <= 8 * 2**20],
    )
    need(spec["timeout"] >= 0 and spec["peak"] > 0, "invalid budget")
    default_name = (
        root.name if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", root.name) else "project"
    )
    spec["target"] = node
    need(all(declared(k, outputs) for k in required), "required outputs must match --out")
    routing = mappings.collect(root, opts, spec, a, source)
    mappings.enforce(
        {
            "code": sum(x[2] for k, x in source.items() if k not in extras),
            "model": sum(
                source[k][2]
                for k in extras
                if k.endswith((".pt", ".pth", ".bin", ".safetensors", ".ckpt"))
            ),
            "data": sum(
                source[k][2]
                for k in extras
                if not k.endswith((".pt", ".pth", ".bin", ".safetensors", ".ckpt"))
            ),
        },
        routing["limits"],
    )
    fingerprints = {k: stamp(root / k) for k in spec["cacheable"]}
    categories = {
        key: "model"
        if key.endswith((".pt", ".pth", ".bin", ".safetensors", ".ckpt", ".onnx"))
        else "data"
        for key in extras
    }
    return dict(
        direct_inputs={k: v["path"] for k, v in opts.get("inputs", {}).items()},
        code_fingerprints=fingerprints,
        categories=categories,
        routing=routing,
        runtime=environments.freeze(root, a, a.env or opts.get("env"), opts, launch, cmd),
        decisions=dict(
            on_busy=options["sources"]["on_busy"],
            timeout=options["sources"]["timeout"],
            vars=options["var_sources"],
            target="cli" if a.on else "project" if opts.get("on") else "default",
            launcher="cli" if a.launcher else "project" if "launcher" in opts else "entry",
            outputs="cli" if a.out else "project" if opts.get("outputs") else "default",
        ),
        project=name(opts.get("name", default_name)),
        source=str(root),
        files=source,
        external=external,
        pins=pins,
        extra_files=sorted(extras),
        mask=os.getenv("CUDA_VISIBLE_DEVICES"),
        spec=spec,
        on=expr,
        count=count,
        exact=exact,
        env=env if (a.env or opts.get("env")) else "auto",
        bindings=bindings,
        prefer=config.node_key(a.prefer),
        busy=busy,
        requires=opts.get("requires", ["torch"] if launch == "torchrun" else []),
        warnings=warnings,
        bytes=sum(x[2] for x in source.values()),
    )


def candidate(data, reserved, strict_check=False):
    n, count, exact = targets(data["on"])
    ns = nodes()
    choices = [n] if n != "auto" else sorted(ns, key=lambda k: k != data["prefer"])
    results = []
    errors = []
    if "runtime" in data and "bound" in data["runtime"]:
        choices = [k for k in choices if k in data["runtime"]["bound"]]
        need(choices, "selected node disappeared", "ENV_CHANGED")
    for key in choices:
        try:
            node = ns[key]
            ctx = (
                environments.select(
                    node, data["runtime"], data.get("requires", []), data["routing"]["limits"]
                )
                if "runtime" in data
                else None
            )
            ready = ctx and ctx["ready"] and ctx["method"] != "docker"
            py = ctx["python"] if ready else "python3"
            obs = rpc(
                node,
                "probe",
                python=py,
                gpu=bool(count),
                requires=[],
                code=data.get("code_fingerprints", {})
                if node["ssh"] and not data["spec"].get("id")
                else {},
            )
            need(
                abs(time.time() - obs["time"]) < 30 and obs["host"] == node["volume"]["host"],
                "stale status or host mismatch",
                "GPU",
            )
            if node["ssh"]:
                need(obs["rsync"], "rsync missing on " + key, "ENV")
            if count and ctx:
                ctx.update(driver_version=obs.get("driver_version"), cuda_runtime_verified=False)
            dev = obs["devices"]
            mask = data["mask"].split(",") if data["mask"] is not None else None
            pool = [
                v["index"]
                for v in dev
                if v["state"] != "restricted"
                and ("gpu_pool" not in node or v["index"] in node["gpu_pool"])
                and (mask is None or str(v["index"]) in mask or v["uuid"] in mask)
            ]
            need(
                count <= len(pool) and (exact is None or set(exact) <= set(pool)),
                key + " count or index outside allowed devices",
                "GPU",
            )
            free = [i for i in pool if dev[i]["state"] == "idle" and (key, i) not in reserved]
            cards = free[:count] if exact is None else exact
            busy = len(cards) < count or not set(cards) <= set(free)
            spec = dict(
                data["spec"],
                python=ctx["python"] if ctx else obs["python"],
                environment=environments.summary(ctx),
                image=ctx.get("image") if ctx else None,
                cards=[] if busy else cards,
                uuids=[] if busy else [dev[i]["uuid"] for i in cards],
                resources={k: resource(v, key) for k, v in data["bindings"].items()},
            )
            sources = mappings.resolve(data, node, spec) if "routing" in data else {}
            if (
                not node["ssh"]
                and not spec.get("image")
                and data.get("source")
                and "destinations" in spec
            ):
                spec.update(
                    direct=data["source"],
                    direct_inputs=data["direct_inputs"],
                    direct_sources={
                        data["external"].get(k, str(P(data["source"]) / k)): s
                        for k, s in data["files"].items()
                    },
                )
                if "route" in spec:
                    spec["route"]["configs"] = {}
                    spec["argv"] = data["spec"]["argv"]
                    spec["env"] = data["spec"]["env"]
            for x in spec["resources"].values():
                rpc(node, "resource_probe", resource=dict(path=x["path"], mount=x["mount"]))
                if strict_check:
                    rpc(node, "validate", resource=x, strict=True, save=False)
            if "routing" in data:
                distinct = {
                    (loc["path"], k): value
                    for loc in spec["resources"].values()
                    for k, value in loc["files"].items()
                }
                spec["transfer_plan"].update(
                    registered_direct_files=len(distinct),
                    registered_direct_bytes=sum(v[0] for v in distinct.values())
                    if all(v[0] != None for v in distinct.values())
                    else None,
                )
            need(
                obs["free"]
                > (data["bytes"] if node["ssh"] else 0)
                + spec.get("transfer_plan", {}).get("staged_bytes", 0)
                + spec["peak"]
                + spec["reserve"],
                key + " lacks disk space for job and reserve",
                "SPACE",
            )
            staged = spec.get("transfer_plan", {}).get("staged_bytes", 0)
            build_bytes = ctx["peak"] if ctx else 0
            target_bytes = data["bytes"] + staged + spec["peak"] + spec["reserve"] + build_bytes
            need(
                obs["free"] > target_bytes
                and obs.get("inodes", 1000000) > 200 + len(data.get("files", {})) + len(sources),
                key + " insufficient space or inodes for preparation",
                "SPACE",
            )
            spec["budget"] = dict(
                target_bytes=target_bytes,
                controller_bytes=data["bytes"] + staged + spec["peak"] + spec["reserve"],
                target_free=obs["free"],
                controller_free=shutil.disk_usage(work()).free if ctx else None,
                reserve=spec["reserve"],
                job_peak=spec["peak"],
                environment_peak=build_bytes,
                code_upper_bytes=data["bytes"],
                environment_upload=ctx["upload_bytes"] if ctx else 0,
                other_jobs_peak=None,
                image_store_peak=None,
                checkpoint_rotation=None,
                wire_bytes=None,
                eta_seconds=None,
            )
            if ctx:
                spec["budget"].update(
                    target_inodes=obs.get("inodes"),
                    controller_inodes=os.statvfs(work()).f_favail,
                    controller_peak_includes_frozen="id" not in spec,
                    logical_payload=True,
                )
                misses = set(data["files"]) - set(obs.get("cached", []))
                traffic = dict(
                    code=0,
                    data=spec["transfer_plan"]["data_bytes"],
                    model=spec["transfer_plan"]["model_bytes"],
                    environment=ctx["upload_bytes"],
                )
                if node["ssh"]:
                    for file in misses:
                        traffic[data["categories"].get(file, "code")] += data["files"][file][2]
                for k in ["code", "model", "data"]:
                    if traffic[k] > data["routing"]["limits"][k] * 2**20 and not any(
                        x in data["routing"]["limits"] for x in data["routing"]["maps"]
                    ):
                        mappings.enforce({k: traffic[k]}, data["routing"]["limits"])
                spec["budget"].update(
                    estimated_upload=traffic,
                    cache_hits=len(obs.get("cached", [])),
                    target_code_copy_upper=data["bytes"] if node["ssh"] else 0,
                    direct_copy=0,
                )
                if not data["spec"].get("id"):
                    need(
                        spec["budget"]["controller_free"] > spec["budget"]["controller_bytes"],
                        "controller budget exceeded",
                        "SPACE",
                    )
            result = dict(
                reservations=[idx for host, idx in reserved if host == key],
                runtime=ctx,
                sources=sources,
                node=key,
                available=free,
                busy=busy,
                spec=spec,
                free=obs["free"],
            )
            results.append(result)
        except (Problem, OSError, KeyError) as e:
            if n != "auto":
                raise
            if getattr(e, "code", "") == "ENV_CHANGED" and data.get("runtime", {}).get("bound"):
                raise
            errors.append(e)
    if not results:
        for e in errors:
            if hasattr(e, "details"):
                raise e
        raise Problem("NODE", " / ".join(map(str, errors)) or "no usable nodes")

    def score(r):
        ctx = r["runtime"] or {}
        budget = r["spec"].get("budget", {})
        return (
            r["busy"],
            not ctx.get("ready", True),
            r["node"] != data["prefer"],
            ctx.get("level") in ("PARTIAL", "INCOMPATIBLE"),
            sum(budget.get("estimated_upload", {}).values()),
            -r["free"],
        )

    chosen = min(results, key=score)
    chosen["bound"] = {
        r["node"]: dict(
            path=r["runtime"]["python"],
            fingerprint=r["runtime"]["fingerprint"],
            reason=r["runtime"]["origin"],
            authorized=r["runtime"]["authorized"],
            node=digest(nodes()[r["node"]]["volume"]),
        )
        for r in results
        if r["runtime"] and "probe_keys" in r["runtime"]
    }
    return chosen
