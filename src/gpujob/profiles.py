"""Per-project settings. Never rewrite someone else's TOML or inspect project imports."""
import copy
import itertools
import os
import re
from pathlib import Path as P

import config as c
import preferences as prefs
from worker import digest, flushdir, lock, need, rel, safe

FIELDS = (
    "on",
    "on_busy",
    "timeout",
    "env",
    "resources",
    "launcher",
    "outputs",
    "required",
    "args",
    "include",
)
LISTS = ("outputs", "required", "args", "include")
MARKERS = (".git", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "package.json")


def overlay(root):
    return c.CFG / "overrides" / (digest(str(root)) + ".toml")


def allowed(root):
    protected = [c.CFG, P.home() / ".ssh", P.home() / ".codex", P.home() / ".config"]
    if c.ROOT:
        protected.append(c.ROOT)
    if (c.CFG / "settings.toml").is_file():
        protected.append(P(c.local()["volume"]["work"]))
    return (
        len(root.parts) >= 3
        and root != P.home()
        and root.parts[1]
        not in ("usr", "bin", "sbin", "sys", "proc", "dev", "etc", "boot", "lib", "lib64")
        and not set(root.parts).intersection(
            {".venv", "venv", "node_modules", ".git", "site-packages"}
        )
        and not any(root == p or p in root.parents or root in p.parents for p in protected)
    )


def scripts(root):
    """One bounded directory listing. A manual relative path is always possible."""
    items = itertools.islice(root.iterdir(), 256)
    return sorted(
        p.name
        for p in items
        if p.suffix in (".py", ".sh")
        and not p.name.startswith(".")
        and not p.is_symlink()
        and p.is_file()
    )


def locate(entry=None):
    cwd = P.cwd()
    records = c.registry("projects")
    if (
        entry
        and "/" in entry
        and entry.split("/")[0] in records
        and not (cwd / entry).exists()
        and not entry.endswith((".py", ".sh"))
    ):
        key, entry = entry.split("/", 1)
        return P(records[key]["source"]), entry, True
    explicit = {P(v["source"]) for v in records.values()}
    guess = None
    for root in (cwd, *cwd.parents):
        if root == P.home() or len(root.parts) < 3:
            break
        if root in explicit or any(
            p.is_file() for p in (root / "gpujob.toml", root / ".gpujob.toml", overlay(root))
        ):
            return root, entry, True
        if any((root / k).exists() for k in MARKERS):
            guess = guess or root
        if (root / ".git").exists():
            break
    if not guess and allowed(cwd):
        # Prefer a conventional project ancestor over a directory containing support modules.
        guess = next(
            (
                d
                for d in (cwd, *cwd.parents)
                if len(d.parts) >= 3
                and d != P.home()
                and any(
                    (d / k).is_file() for k in ("train.py", "infer.py", "evaluate.py", "main.py")
                )
            ),
            None,
        )
        if not guess and scripts(cwd):
            guess = cwd
    return guess or cwd, entry, bool(guess)


def merge(base, changes):
    result = dict(base)
    if changes and not base:
        result["on"] = "ask"  # A partial profile must not silently select a device.
    for k, v in changes.items():
        if k == "scripts":
            sections = dict(base.get(k, {}))
            for filename, fields in v.items():
                sections[filename] = {**sections.get(filename, {}), **fields}
            result[k] = sections
        else:
            result[k] = v
    return result


def state(root):
    direct = [root / n for n in ("gpujob.toml", ".gpujob.toml") if (root / n).is_file()]
    need(len(direct) <= 1, "choose a single gpujob.toml", "CONFLICT")
    records = [
        c.CFG / "projects" / (k + ".toml")
        for k, x in c.registry("projects").items()
        if P(x["source"]) == root
    ]
    need(len(records) <= 1, "multiple external registrations", "CONFLICT")
    path = overlay(root)
    files = records or direct
    base = c.toml(files[0]) if files else {}
    raw = c.toml(path) if path.is_file() else {}
    need(not raw or raw.get("source") == str(root), "project identity changed", "IDENTITY")
    current = {k: v for k, v in raw.items() if k != "source"}
    for section in prefs.sections(current):
        validate({k: v for k, v in section.items() if k in FIELDS and k != "on"})
    revision = digest(
        [(str(f), safe(f).read_bytes().hex()) for f in [*records, *direct, path] if f.is_file()]
    )
    return dict(
        root=root,
        base=base,
        current=current,
        path=path,
        revision=revision,
        base_file=files[0] if files else None,
        shadowed=direct if records else [],
        configured=bool(files or raw),
    )


def resolved_fields(profile, layer, entry=None, args=None):
    """Shared between the settings preview and the submission snapshot."""
    values = dict(
        on=None,
        env=None,
        launcher="python"
        if entry and entry.endswith(".py")
        else "bash"
        if entry and entry.endswith(".sh")
        else "argv"
        if entry
        else None,
        resources={},
        outputs=["outputs"],
        required=[],
        args=[],
        include=[],
    )
    sources = dict.fromkeys(values, "default")
    for label, obj in (("project", profile), ("entry", layer)):
        for key in values.keys() & obj.keys():
            values[key] = obj[key]
            sources[key] = label
    if args:
        for k, flag in (("on", "on"), ("env", "env"), ("launcher", "launcher"), ("outputs", "out")):
            if getattr(args, flag, None):
                values[k] = getattr(args, flag)
                sources[k] = "cli"
        if getattr(args, "include", []):
            values["include"] = args.include + values["include"]
            sources["include"] = "cli+" + sources["include"]
    return values, sources


def is_private(value):
    return bool(
        prefs.SECRET.search(str(value))
        or re.search(
            r"(?i)(?:^|\s)--?(?:\w+[-_])*(?:password|secret|token|credential|api[-_]?key|private[-_]?key)(?:\s|=|$)",
            str(value),
        )
    )


def public(values):
    return {
        k: (None if is_private(v) or (isinstance(v, list) and any(is_private(a) for a in v)) else v)
        for k, v in values.items()
        if k in FIELDS
    }


def dependencies(bindings, target=None):
    status = {}
    for key, ref in bindings.items():
        prefs.variable(key)
        mapped = ref.startswith("map:")
        name = c.name(ref[4:] if mapped else ref.removeprefix("resource:"))
        locs = (
            c.registry("maps").get(name, {})
            if mapped
            else c.registry("resources").get(name, {}).get("locations", {})
        )
        missing = not locs or target and target not in ("ask", "auto") and target not in locs
        status[key] = dict(
            name=name,
            kind="map" if mapped else "resource",
            state="missing" if missing else "registered",
            nodes=sorted(locs),
        )
    return status


def remembered_path(root, on, entry):
    target = (on or "").split(":")[0]
    if target and target not in ("auto", "ask"):
        import selection

        for scope in (entry, "*"):
            if scope:
                f = selection.memory_file(dict(root=str(root)), dict(name=target), scope)
                if f.is_file():
                    return selection.read(safe(f))["path"]


def display_fields(root, profile, layer, entry):
    values, sources = resolved_fields(profile, layer, entry)
    if not values["env"]:
        remembered = remembered_path(root, values["on"], entry)
        if remembered:
            values["env"] = remembered
            sources["env"] = "remembered"
    return values, sources


def describe(root, profile, layer, entry, preferences):
    data = state(root)
    values, sources = display_fields(root, profile, layer, entry)
    target = (values["on"] or "").split(":")[0]
    files = {}
    for k, source in {**preferences, **sources}.items():
        if source in ("project", "entry"):
            fields = (
                data["current"]
                if source == "project"
                else data["current"].get("scripts", {}).get(entry, {})
            )
            if k in fields or data["base_file"]:
                files[k] = str(data["path"] if k in fields else data["base_file"])
    return dict(
        values=public(values),
        field_sources=sources,
        field_files=files,
        configured=data["configured"],
        project_name=profile.get("name", root.name),
        revision=data["revision"],
        file=str(data["base_file"]) if data["base_file"] else None,
        external=str(data["path"]) if data["path"].is_file() else None,
        shadowed=list(map(str, data["shadowed"])),
        bindings=dependencies(values["resources"], target),
        estimated_upload=None,
    )


def seconds(value):
    m = re.fullmatch(r"([0-9]{1,10})([smh]?)", str(value).strip().lower())
    need(m, "use seconds, 20m or 2h", "PREFERENCE")
    total = int(m[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[m[2]]
    prefs.check("timeout", total)
    return total


def validate(section, effective=None):
    import project

    for k, v in section.items():
        need(k in FIELDS, "unknown project field", "USAGE")
        if k in LISTS:
            need(
                isinstance(v, list) and all(isinstance(t, str) for t in v),
                "expected a list",
                "USAGE",
            )
            if k != "args":
                need(k != "outputs" or v, "choose an output directory", "PATH")
                for path in v:
                    need(not project.sensitive(path), "private path", "PATH")
                    if k != "outputs" or not P(path).is_absolute():
                        rel(path)
        if k == "resources":
            need(
                isinstance(v, dict)
                and all(isinstance(x, str) and not is_private(x) for x in v.values()),
                "invalid bindings",
                "RESOURCE",
            )
            for key in v:
                prefs.variable(key)
        else:
            need(k in LISTS or isinstance(v, (str, int)), "invalid project setting", "PREFERENCE")
            need(
                not is_private(v) and not (k in LISTS and any(is_private(x) for x in v)),
                "private value rejected",
                "VARIABLE",
            )
        if k in ("timeout", "on_busy"):
            prefs.check(k, v)
        if k == "launcher":
            need(v in ("python", "torchrun", "bash", "argv"), "unsupported launcher", "USAGE")
        if k == "env":
            need(isinstance(v, str) and v.strip(), "empty interpreter", "ENV")
        if k == "on" and v != "ask":
            need(isinstance(v, str), "invalid target", "TARGET")
            node, count, cards = project.targets(v)
            if node != "auto":
                pool = c.nodes()[node].get("gpu_pool")
                need(
                    pool is None or (count <= len(pool) and (not cards or set(cards) <= set(pool))),
                    "outside the registered GPU pool",
                    "GPU",
                )
    if effective is not None:
        target = (effective.get("on") or "").split(":")[0]
        for k, info in dependencies(effective.get("resources", {}), target).items():
            need(info["state"] != "missing", "check registration and node for " + k, "RESOURCE")
        for arg in effective.get("args", []):
            for key in re.findall(r"\{resource\.([\w.-]+)\}", arg):
                need(key in effective.get("resources", {}), "missing resource binding", "RESOURCE")


def draft(entry=None):
    _, root, _, _ = prefs.context(True)
    need(allowed(root), "choose a project directory", "PROJECT")
    data = state(root)
    if entry:
        path = safe(P.cwd() / rel(entry))
        need(
            root in path.parents and path.is_file(), "choose a script inside the project", "PROJECT"
        )
        entry = rel(str(path.relative_to(root)))
    data.update(entry=entry, changes=copy.deepcopy(data["current"]))
    return data


def section(d, write=False):
    if not d["entry"]:
        return d["changes"]
    if write:
        return d["changes"].setdefault("scripts", {}).setdefault(d["entry"], {})
    return d["changes"].get("scripts", {}).get(d["entry"], {})


def update(d, fields, clear=()):
    # A failed edit leaves the previous draft intact.
    candidate = dict(section(d))
    for k in clear:
        need(k in FIELDS, "unknown field to reset", "USAGE")
        candidate.pop(k, None)
    candidate.update(fields)
    validate(candidate)
    out = section(d, True)
    out.clear()
    out.update(candidate)
    if d["entry"] and not out:
        scripts = d["changes"]["scripts"]
        scripts.pop(d["entry"])
        if not scripts:
            d["changes"].pop("scripts")


def preview(d):
    profile = merge(d["base"], d["changes"])
    layer = profile.get("scripts", {}).get(d["entry"], {})
    data = prefs.effective(prefs.load(), d["root"], profile, layer, preview=True)
    values, sources = display_fields(d["root"], profile, layer, d["entry"])
    for k in ("on_busy", "timeout"):
        values[k] = data[k]
        sources[k] = data["sources"][k]
    before = section(dict(d, changes=d["current"]))
    after = section(d)
    return dict(
        root=str(d["root"]),
        entry=d["entry"],
        revision=d["revision"],
        values=public(values),
        sources=sources,
        estimated_upload=None,
        bindings=dependencies(values["resources"], (values["on"] or "").split(":")[0]),
        diff={
            k: [public(before).get(k), public(after).get(k)]
            for k in FIELDS
            if before.get(k) != after.get(k)
        },
    )


def save(d, export=False):
    root = d["root"]
    effective = merge(d["base"], d["changes"])
    for layer in [effective, *effective.get("scripts", {}).values()]:
        settings = {**effective, **layer}
        validate({}, settings)
        for key in settings.get("resources", {}):
            need(
                key not in settings.get("vars", {})
                and key not in prefs.load().get("projects", {}).get(str(root), {}).get("vars", {}),
                "variable already assigned: " + key,
                "VARIABLE",
            )
    safe(c.CFG).mkdir(parents=True, exist_ok=True)
    with lock(c.CFG / "register.lock", True):
        now = state(root)
        need(now["revision"] == d["revision"], "configuration changed; reopen settings", "CONFLICT")
        path = d["path"]
        if export:
            need(
                not now["base_file"] and not now["current"],
                "project file or overlay exists; use private settings",
                "CONFLICT",
            )
            need(d["changes"], "nothing to export", "MISSING")
            path = root / "gpujob.toml"
            c.save_toml(path, effective)
        elif d["changes"]:
            c.save_toml(path, dict(d["changes"], source=str(root)), True)
        elif path.is_file():
            backup = c.CFG / "removed"
            backup.mkdir(exist_ok=True)
            path.rename(backup / (path.stem + "-" + os.urandom(6).hex() + ".toml"))
            flushdir(path.parent)
    return dict(
        saved=True,
        submitted=False,
        path=str(path),
        reset=not d["changes"],
        revision=state(root)["revision"],
    )


def plan(d, request):
    from scheduler import submit
    from copy import copy

    a = copy(request)
    a.dry_run = True
    a.draft = d
    return submit(a)


def configure(a):
    need(not a.key and not a.value and not a.replace, "use config apply --on ...", "USAGE")
    d = draft(a.entry)
    if a.expect:
        need(d["revision"] == a.expect, "reload config", "CONFLICT")
    if a.op == "reset":
        need(
            not (
                a.write_project
                or a.bind
                or a.clear
                or any(getattr(a, k, None) is not None for k in FIELDS)
            ),
            "reset takes no settings",
            "USAGE",
        )
        if a.entry:
            update(d, {}, FIELDS)
        else:
            d["changes"] = {}
    else:
        fields = {k: getattr(a, k) for k in FIELDS if getattr(a, k, None) is not None}
        if "timeout" in fields:
            fields["timeout"] = seconds(fields["timeout"])
        if a.bind:
            bindings = dict(preview(d)["values"]["resources"])
            seen = set()
            for pair in a.bind:
                key, sep, val = pair.partition("=")
                need(sep and val, "use NAME=resource or NAME=map:directory", "RESOURCE")
                prefs.variable(key)
                need(key not in seen, "duplicate binding: " + key, "CONFLICT")
                seen.add(key)
                bindings[key] = val
            fields["resources"] = bindings
        need(fields or a.clear, "choose a setting", "USAGE")
        update(d, fields, a.clear)
    result = dict(preview(d), saved=False, submitted=False)
    if not a.entry and a.op == "reset":
        result["removed_scripts"] = list(d["current"].get("scripts", {}))
    if a.plan or a.preview:
        validate({}, result["values"])
    if a.plan:
        need(
            not a.entry or P(a.entry) == P(a.plan),
            "use the same script for --entry and --plan",
            "USAGE",
        )
        from cli import plan_args

        result["plan"] = plan(d, plan_args(a.plan))
    if not a.preview and not a.plan:
        result.update(save(d, a.write_project))
    return result
