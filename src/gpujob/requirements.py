"""Small project dependency hints. Never execute a project or solve a lockfile."""
import ast, re, sys, tomllib
from worker import digest, safe, need
from envscan import norm, FRAMEWORKS

try:
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version
except ImportError:
    SpecifierSet = None


def satisfies(value, spec):
    if not spec:
        return True
    if not value:
        return None
    if SpecifierSet:
        try:
            return SpecifierSet(spec).contains(Version(value), prereleases=True)
        except ValueError:
            return None

    def release(v):
        if not re.fullmatch(r"\d+(?:\.\d+){0,5}", v):
            return None
        parts = list(map(int, v.split(".")))
        return parts + [0] * (6 - len(parts))

    for term in spec.split(","):
        m = re.fullmatch(r"(==|!=|<=|>=|<|>)(.+)", term.strip())
        if not m:
            return None
        op, expected = m.groups()
        if op == "==" and value == expected:
            continue
        a, b = release(value), release(expected)
        if a is None or b is None:
            return None
        if not {"==": a == b, "!=": a != b, ">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b}[op]:
            return False
    return True


def infer(root, entry):
    modules = set()
    if not entry or not entry.endswith(".py"):
        return modules
    seen = set()

    def visit(path):
        if path in seen or len(seen) >= 10 or not path.is_file() or path.stat().st_size > 524288:
            return
        if path.resolve() != path or root not in path.parents:
            return
        seen.add(path)
        try:
            tree = ast.parse(path.read_bytes())
        except (SyntaxError, ValueError):
            return
        for line in tree.body:
            if isinstance(line, ast.Import):
                names = [a.name for a in line.names]
            elif isinstance(line, ast.ImportFrom) and line.module and not line.level:
                names = [line.module]
            else:
                continue
            for name in names:
                k = name.split(".")[0]
                if k in sys.stdlib_module_names or k == "__future__":
                    continue
                local = next(
                    (
                        d / k
                        for d in (path.parent, root, root / "src")
                        if (d / k).is_dir() or (d / (k + ".py")).is_file()
                    ),
                    None,
                )
                if local:
                    visit(local / "__init__.py" if local.is_dir() else local.with_suffix(".py"))
                else:
                    modules.add(k)

    visit(root / entry)
    return modules


def analyze(root, entry, opts, launcher, module=None):
    constraints = {}
    notes = []
    files = {}
    explicit = set()

    def add(text, where):
        if not isinstance(text, str):
            notes.append(where + ": unsupported entry")
            return
        text = text.partition("#")[0].strip()
        if not text:
            return
        m = re.fullmatch(
            r"([A-Za-z0-9_][\w.-]*)\s*((?:(?:==|!=|>=|<=|>|<|~=)\s*[\w.+*-]+\s*,?\s*)*)", text
        )
        if not m:
            notes.append(where + ": unsupported condition or dependency")
            return
        key = norm(m[1])
        spec = m[2].replace(" ", "").rstrip(",")
        constraints[key] = ",".join(filter(None, [constraints.get(key), spec]))

    def content(name):
        p = root / name
        if not p.is_file():
            return ""
        if p.resolve() != p or safe(p).stat().st_size > 1048576:
            notes.append(name + ": linked or too large")
            return ""
        raw = p.read_text(errors="replace")
        files[name] = digest(raw)
        return raw

    for name in ("requirements.lock", "requirements.txt"):
        for line in content(name).splitlines():
            add(line, name)
    pyproject = content("pyproject.toml")
    if pyproject:
        try:
            project = tomllib.loads(pyproject).get("project", {})
            if project.get("requires-python"):
                add("python" + project["requires-python"], "pyproject.toml")
            for item in project.get("dependencies", []):
                add(item, "pyproject.toml")
            if "dependencies" in project.get("dynamic", []):
                notes.append("pyproject.toml: dynamic dependencies")
        except (ValueError, TypeError, AttributeError):
            notes.append("pyproject.toml: could not parse project requirements")
    for name in ("environment.yml", "environment.yaml"):
        active = False
        for line in content(name).splitlines():
            if line.strip() == "dependencies:":
                active = True
                continue
            if active and line.strip().startswith("- "):
                v = line.strip()[2:].strip().strip("'\"")
                if v == "pip:":
                    continue
                m = re.fullmatch(r"([\w.-]+)=(\d+(?:\.\d+)*)", v)
                add(m[1] + "==" + m[2] + ".*" if m else v, name)
            elif line and not line[0].isspace():
                active = False
    for name in ("uv.lock", "poetry.lock", "conda-lock.yml", "Pipfile.lock"):
        if (root / name).exists():
            notes.append(name + ": transitive lock not resolved")
            files[name] = [(root / name).lstat().st_size, (root / name).lstat().st_mtime_ns]
    raw = opts.get("requires", [])
    need(isinstance(raw, list) and all(isinstance(i, str) for i in raw), "requires must be a list")
    for item in raw:
        add(item, "requires")
        explicit.add(norm(re.split("[<>=!~]", item)[0].strip()))
    if launcher in ("torchrun", "accelerate", "deepspeed"):
        k = norm(launcher)
        explicit.add(k)
        constraints.setdefault(k, "")
    hints = infer(root, entry)
    if module and all(s.isidentifier() for s in module.split(".")):
        top = module.split(".")[0]
        file = module.replace(".", "/")
        cwd = root / opts.get("cwd", ".")
        for base in (cwd, root, root / "src"):
            path = base / (file + ".py")
            if (base / file).is_dir():
                path = base / file / "__main__.py"
            if path.is_file() and root in path.parents:
                hints.update(infer(root, str(path.relative_to(root))))
                break
        else:
            if top not in sys.stdlib_module_names:
                hints.add(top)
    inferred = sorted(hints)
    for item in inferred:
        constraints.setdefault(norm(item), "")
    need(
        len(constraints) <= 512,
        "too many direct dependencies; use a smaller manifest",
        "ENV_CONSTRAINT",
    )
    keys = sorted(
        set(FRAMEWORKS) | set(constraints) | set(inferred) | {k for k in raw if k.isidentifier()}
    )
    return dict(
        needs=constraints,
        explicit=sorted(explicit),
        inferred=inferred,
        keys=keys,
        files=files,
        notes=list(dict.fromkeys(notes))[:12],
        launcher=launcher,
    )


def assess(source, x, contract, strict):
    missing = []
    diff = {}
    unknown = []
    present = {norm(v) for v in x["modules"]}
    needs = contract["needs"]
    for k, spec in needs.items():
        actual = x["python"] if k == "python" else x["packages"].get(k)
        if actual is None and k not in present:
            missing.append(k)
            continue
        fits = satisfies(actual, spec)
        if fits is None:
            unknown.append(k)
        if fits is False:
            diff[k] = dict(expected=spec, actual=actual)
    changes = {}
    for key in sorted(set(needs) | set(FRAMEWORKS) | {"python", "torch_cuda"}):

        def value(meta):
            return meta.get(key) if key in ("python", "torch_cuda") else meta["packages"].get(key)

        left, right = value(source), value(x)
        if left != right and (key in needs or (left and right) or key == "python"):
            changes[key] = [left, right]
    ambiguous = [k for k in changes if k in needs and not needs[k] and changes[k][0]]
    strict_diff = [
        k
        for k in changes
        if (k in needs or (k == "torch_cuda" and "torch" in needs))
        and changes[k][0]
        and not needs.get(k)
    ]
    if (
        strict
        and source["python"].split(".")[:2] != x["python"].split(".")[:2]
        and "python" not in needs
    ):
        strict_diff.append("python")
    if missing or diff or (strict and strict_diff):
        level = "INCOMPATIBLE"
    elif unknown or contract["notes"] or ambiguous:
        level = "PARTIAL"
    elif not needs:
        level = "UNKNOWN"
    elif any(needs.values()) or changes:
        level = "COMPATIBLE"
    else:
        level = "EXACT"
    return dict(
        level=level,
        missing=sorted(missing),
        dependency_diff=diff,
        framework_diff=changes,
        unknown=unknown,
        unconfirmed=ambiguous,
        strict_diff=sorted(set(strict_diff)) if strict else [],
        platform_changed=source["arch"] != x["arch"],
        limitations=contract["notes"],
    )
