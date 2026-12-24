"""Controller-only preferences. The same resolution is used by config and job snapshots."""
import os, re, sys
from pathlib import Path as P
import config as c
from worker import need, Problem, lock, safe

DEFAULTS = dict(language="auto", on_busy="queue", timeout=0)
RESERVED = re.compile(
    r"SECRET|TOKEN|PASS|KEY|CREDENTIAL|CUDA_VISIBLE|^LD_|^DYLD_|^BASH_ENV|^GPUJOB_|^MASTER_|"
    r"^(?:HOME|PATH|TMPDIR|TMP|TEMP|PYTHONPATH|PYTHONHOME|PYTHONSTARTUP|PYTHONINSPECT|"
    r"PYTHONNOUSERSITE|PYTHONDONTWRITEBYTECODE|PYTHONUNBUFFERED|WORLD_SIZE|LOCAL_WORLD_SIZE|"
    r"RANK|LOCAL_RANK|GROUP_RANK|ROLE_RANK|ROLE_WORLD_SIZE|NVIDIA_VISIBLE_DEVICES|ENV|"
    r"HF_HOME|TORCH_HOME|TORCH_EXTENSIONS_DIR|CUDA_CACHE_PATH|TRITON_CACHE_DIR|XDG_CACHE_HOME|"
    r"WANDB_DIR|MPLCONFIGDIR|TORCHINDUCTOR_CACHE_DIR)$"
)
SECRET = re.compile(
    r"(?i)(?:\b(?:bearer|basic)\s+\S+|(?:password|passwd|secret|credential|token|api[_-]?key)\s*[:=]|"
    r"-----BEGIN [^-]*PRIVATE KEY|://[^\s/]+:[^\s/]+@|(?:github_pat_|gh[pousr]_|sk-|hf_|AKIA)[\w-]{8,}|"
    r"\beyJ[\w-]+\.[\w-]+\.[\w-]+|[\x00-\x1f\x7f-\x9f])"
)


def variable(key, value="", bindings=()):
    need(
        isinstance(key, str)
        and re.fullmatch(r"[A-Z_][A-Z0-9_]*", key)
        and not RESERVED.search(key),
        "reserved or sensitive variable name (including TOKEN)",
        "VARIABLE",
    )
    need(isinstance(value, str) and not SECRET.search(value), "unsafe variable value", "VARIABLE")
    need(key not in bindings, "resource binding already uses this variable", "VARIABLE")


def public_vars(variables):
    values = {}
    for k, v in variables.items():
        try:
            variable(k, v)
        except Problem:
            v = None
        values[k] = v
    return values


def sections(profile):
    return (profile, *profile.get("tasks", {}).values(), *profile.get("scripts", {}).values())


def public_profile(profile):
    import profiles

    for section in sections(profile):
        if "vars" in section:
            section["vars"] = public_vars(section["vars"])
        for key in ("args", "command", "env"):
            if key in section and (
                profiles.is_private(section[key])
                or isinstance(section[key], list)
                and any(profiles.is_private(x) for x in section[key])
            ):
                section[key] = None
    return profile


def check(key, value):
    if key == "language":
        need(value in ("auto", "en", "zh-CN"), "language: auto | zh-CN | en", "PREFERENCE")
    elif key == "on_busy":
        need(value in ("queue", "fail"), "on_busy: queue | fail", "PREFERENCE")
    elif key == "timeout":
        need(
            type(value) is int and 0 <= value <= 2147483647,
            "timeout: 0..2147483647 seconds",
            "PREFERENCE",
        )
    else:
        raise Problem("PREFERENCE", "unknown setting")
    return value


def language(choice):
    if choice != "auto":
        return choice
    locale = next((os.environ[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if os.getenv(k)), "")
    return "zh-CN" if locale.lower().startswith("zh") else "en"


def load():
    path = c.CFG / "preferences.toml"
    data = c.toml(path) if path.exists() else {}
    for k in DEFAULTS.keys() & data.keys():
        check(k, data[k])
    groups = data.get("projects", {})
    need(
        isinstance(groups, dict)
        and all(
            isinstance(x, dict) and isinstance(x.get("vars", {}), dict) for x in groups.values()
        ),
        "check " + str(path),
        "CONFIG_INVALID",
    )
    return data


def effective(data, root, profile, entry=None, busy=None, *, preview=False):
    """Source labels describe the value that won, not an ordered list of guesses."""
    entry = entry or {}
    values = DEFAULTS.copy()
    sources = {k: "default" for k in values}
    for source, layer in (
        ("user", data),
        ("project", profile),
        ("entry", entry),
        ("cli", {"on_busy": busy} if busy is not None else {}),
    ):
        for k in values:
            if k in layer and (k != "language" or source == "user"):
                values[k] = check(k, layer[k])
                sources[k] = source
    bindings = entry.get("resources", profile.get("resources", {}))
    changes = data.get("projects", {}).get(str(root), {}).get("vars", {})
    variables = {}
    origins = {}
    for source, layer in (
        ("project", profile.get("vars", {})),
        ("override", changes),
        ("entry", entry.get("vars", {})),
    ):
        need(isinstance(layer, dict), "vars must be a table", "VARIABLE")
        for k, v in layer.items():
            try:
                variable(k, v, bindings)
            except Problem:
                if not preview:
                    raise
                v = None
            variables[k] = v
            origins[k] = source
    return dict(**values, sources=sources, vars=variables, var_sources=origins)


def context(explicit=False, entry=None):
    import project

    data = load()
    root, profile, _, known = project.locate(None)
    import profiles

    usable = (known or explicit or str(root) in data.get("projects", {})) and profiles.allowed(root)
    if explicit or entry:
        need(usable, "choose a project with config --project DIR", "PROJECT")
    if not usable:
        root, profile = None, {}
    layer = {}
    if entry:
        actual, options, _, _ = project.resolve(entry, [])
        need(actual == root, "entry belongs to another project", "PROJECT")
        layer = options["_entry"]
    return data, root, profile, layer


def summary(explicit=False, entry=None):
    data, root, profile, layer = context(explicit, entry)
    result = effective(data, root, profile, layer, preview=True)
    result.update(
        user={k: data[k] for k in DEFAULTS if k in data},
        project=str(root) if root else None,
        locale=language(result["language"]),
        nodes=sorted(c.registry("nodes")),
        environments=sorted(c.registry("env")),
        maps=sorted(c.registry("maps")),
        overrides=sorted(data.get("projects", {}).get(str(root), {}).get("vars", {})),
    )
    if root is not None:
        import profiles

        script = (
            str((P.cwd() / entry).relative_to(root))
            if entry and (P.cwd() / entry).is_file()
            else entry
        )
        result.update(profiles.describe(root, profile, layer, script, result["sources"]))
        result["sources"].update(result.pop("field_sources"))
    return result


def change(key, value, explicit=False, replace=False, expected=None):
    """Never prompt or perform SSH under the registration lock."""
    if key == "timeout" and value is not None:
        from profiles import seconds

        value = seconds(value)
    is_var = key.startswith("vars.")
    if not is_var:
        need(key in DEFAULTS, "unknown setting", "PREFERENCE")
        if value is not None:
            check(key, value)
    else:
        variable(key[5:], value if value is not None else "")
    safe(c.CFG).mkdir(parents=True, exist_ok=True)
    with lock(c.CFG / "register.lock", True):
        data, root, profile, _ = context(explicit)
        if expected is not None:
            now = summary(explicit)
            if is_var:
                var = key[5:]
                same = now["project"] == expected["project"] and all(
                    now[part].get(var) == expected[part].get(var)
                    for part in ("vars", "var_sources")
                )
            else:
                same = now["user"].get(key) == expected["user"].get(key)
            need(same, "configuration changed, reload", "CONFLICT")
        target = data
        if is_var:
            key = key[5:]
            need(root is not None, "choose a project with config --project DIR", "PROJECT")
            if value is not None:
                for layer in sections(profile):
                    variable(key, value, layer.get("resources", {}))
                need(
                    replace or key not in profile.get("vars", {}),
                    "project declares this variable; confirm with --replace",
                    "CONFLICT",
                )
            target = (
                data.setdefault("projects", {}).setdefault(str(root), {}).setdefault("vars", {})
            )
        if value is None:
            if key not in target:
                return
            del target[key]
            if is_var and not target:
                group = data["projects"][str(root)]
                del group["vars"]
                if not group:
                    del data["projects"][str(root)]
                if not data["projects"]:
                    del data["projects"]
        else:
            target[key] = value
        c.save_toml(c.CFG / "preferences.toml", data, True)


def interactive(a):
    return (
        not (
            a.json
            or getattr(a, "no_input", False)
            or any(
                os.getenv(k)
                for k in ("CI", "CODEX_THREAD_ID", "CODEX_SANDBOX", "GPUJOB_NONINTERACTIVE")
            )
        )
        and sys.stdin.isatty()
        and sys.stdout.isatty()
    )


def command(a):
    from profiles import FIELDS

    if a.project:
        p = safe(P(a.project).expanduser().absolute())
        need(p.is_dir(), "choose an existing project directory", "PROJECT")
        os.chdir(p)
    explicit = bool(a.project)
    if a.op in ("apply", "reset"):
        import profiles

        return profiles.configure(a)
    need(
        not (
            a.plan
            or a.preview
            or a.write_project
            or a.clear
            or a.expect
            or a.bind
            or any(getattr(a, k, None) is not None for k in FIELDS)
        ),
        "use config apply for project fields",
        "USAGE",
    )
    if a.op is None:
        need(not (a.key or a.value or a.replace), "config set KEY VALUE", "USAGE")
    if a.op is None and not a.entry and interactive(a):
        from tui import run

        run(explicit)
        return
    if a.op in ("set", "unset"):
        need(
            a.key and (a.op == "set") == (a.value is not None) and not a.entry,
            "config set KEY VALUE | unset KEY",
            "USAGE",
        )
        change(a.key, a.value, explicit, a.replace)
    else:
        need(a.value is None and not a.replace, "config get [KEY]", "USAGE")
    info = summary(explicit, a.entry)
    if a.key:
        if a.key.startswith("vars."):
            k = a.key[5:]
            need(info["project"], "choose a project with config --project DIR", "PROJECT")
            return dict(
                key=a.key,
                value=info["vars"].get(k),
                source=info["var_sources"].get(k),
                project=info["project"],
            )
        if a.key in info.get("values", {}):
            return dict(key=a.key, value=info["values"][a.key], source=info["sources"][a.key])
        need(a.key in DEFAULTS, "unknown setting", "PREFERENCE")
        return dict(key=a.key, value=info[a.key], source=info["sources"][a.key])
    return info
