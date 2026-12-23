"""Bounded, non-recursive Linux environment inventory. Also runs on Python 3.7 workers."""
import json
import os
import platform
import re
import stat
import subprocess
import time
from pathlib import Path as P
from itertools import islice
import worker as w

SYSTEM = "/usr/bin/python3"
FRAMEWORKS = ("torch", "torchvision", "transformers", "numpy", "accelerate", "deepspeed", "triton")
DIST = {
    "PIL": "pillow",
    "yaml": "pyyaml",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "torchrun": "torch",
}


def norm(name):
    return re.sub(r"[-_.]+", "-", DIST.get(name, name)).lower()


def owner(path):
    st = path.stat()
    return st.st_uid in (0, os.getuid()) and not st.st_mode & 0o002


def inspect_path(exe, trusted=False):
    p = P(exe)
    w.need(
        p.is_absolute() and ".." not in p.parts and not re.search(r"[\x00-\x1f]", exe),
        "provide an absolute interpreter path",
        "ENV_NOT_FOUND",
    )
    try:
        st = p.stat()
        w.need(
            stat.S_ISREG(st.st_mode) and os.access(str(p), os.X_OK | os.R_OK),
            "not executable: " + exe,
            "ENV_PERMISSION_DENIED",
        )
        real = p.resolve()
        w.need(
            re.fullmatch(r"(?:python|pypy)(?:\d+(?:\.\d+)*)?[tdm]*", real.name),
            "expected a Python executable: " + str(real),
            "ENV_BROKEN",
        )
        paths = {real, real.parent, real.parent.parent, p.parent, p.parent.parent}
        w.need(
            all(owner(t) for t in paths),
            "unsafe owner or write permissions: " + exe,
            "ENV_PERMISSION_DENIED",
        )
        w.need(
            trusted or not any(t.stat().st_mode & 0o020 for t in paths),
            "shared environment, verify owner and select absolute path: " + exe,
            "ENV_PERMISSION_DENIED",
        )
        with real.open("rb") as fp:
            magic = fp.read(20)
        w.need(magic[:4] == b"\x7fELF", "not a native Python executable: " + exe, "ENV_BROKEN")
        native = {"x86_64": 62, "aarch64": 183}.get(platform.machine())
        if native:
            w.need(
                int.from_bytes(magic[18:20], "little") == native,
                "wrong executable architecture",
                "ENV_PLATFORM_INCOMPATIBLE",
            )
        return [
            str(real),
            st.st_dev,
            st.st_ino,
            st.st_size,
            st.st_mtime_ns,
            st.st_ctime_ns,
            p.lstat().st_ino,
        ]
    except (FileNotFoundError, NotADirectoryError):
        raise w.Problem("ENV_NOT_FOUND", "missing interpreter: " + exe)
    except PermissionError:
        raise w.Problem("ENV_PERMISSION_DENIED", "cannot access " + exe)
    except (OSError, RuntimeError) as exc:
        raise w.Problem("ENV_BROKEN", str(exc))


def env_type(base, origin):
    if origin == "system":
        return "system"
    if origin == "managed":
        return "cache"
    if (base / "conda-meta").is_dir():
        return "conda"
    cfg = base / "pyvenv.cfg"
    if cfg.is_file() and not cfg.is_symlink() and cfg.stat().st_size <= 65536:
        return "uv" if re.search(r"(?mi)^uv\s*=", cfg.read_text(errors="replace")) else "venv"
    return "python"


def readable_root(p):
    w.need(
        p.is_absolute()
        and ".." not in p.parts
        and len(p.parts) >= 3
        and p != P.home()
        and not os.path.ismount(str(p)),
        "choose a dedicated envs/ folder",
        "ENV_PERMISSION_DENIED",
    )
    w.need(
        not (str(p).startswith("/home/") and P.home() not in p.parents),
        "foreign home",
        "ENV_PERMISSION_DENIED",
    )
    try:
        w.need(
            p.resolve() == p and p.is_dir() and owner(p) and os.access(str(p), os.R_OK | os.X_OK),
            "not a readable environment root: " + str(p),
            "ENV_PERMISSION_DENIED",
        )
    except PermissionError:
        raise w.Problem("ENV_PERMISSION_DENIED", "cannot inspect root: " + str(p))
    return str(p)


def sites(dirs):
    """Read plain path entries once. Never evaluate executable .pth lines."""
    result = []
    for site in dirs:
        if not site.is_dir() or not owner(site):
            continue
        base = site.resolve()
        if base in result:
            continue
        result.append(base)
        for pth in sorted(islice(base.glob("*.pth"), 32)):
            if (
                pth.is_symlink()
                or not pth.is_file()
                or pth.stat().st_size > 65536
                or not owner(pth)
            ):
                continue
            for v in pth.read_text(errors="replace").splitlines()[:128]:
                if not v or v.startswith(("#", "import ", "import\t")):
                    continue
                extra = (base / v).resolve()
                if str(extra).startswith("/home/") and P.home() not in extra.parents:
                    continue
                if len(extra.parts) < 3 or extra in result or len(result) >= 24:
                    continue
                if extra.is_dir() and owner(extra):
                    result.append(extra)
    return result


def cuda_version(dirs):
    for d in dirs:
        v = d / "torch/version.py"
        if v.is_file() and not v.is_symlink() and v.stat().st_size < 65536:
            match = re.search(r"""(?m)^cuda[^=]*=\s*['"]([^'"]+)""", v.read_text(errors="replace"))
            if match:
                return match[1]


def metadata(base, keys):
    info = {}
    roots = list(islice((base / "lib").glob("python3.*/site-packages"), 4))
    if base == P("/usr"):
        roots.append(P("/usr/lib/python3/dist-packages"))
    dirs = sites(roots)
    for site in dirs:
        for x in islice(site.iterdir(), 6000):
            m = re.match(r"(.+?)-([0-9][^/]*)\.(?:dist|egg)-info$", x.name)
            if m and norm(m[1]) in keys:
                info.setdefault(norm(m[1]), m[2])
    return info, cuda_version(dirs)


def catalog(work, q):
    home = P.home()
    roots = q.get("roots", [])
    items = {}
    warnings = []
    deadline = time.monotonic() + 5

    def include(py, origin, approved=False, label=None):
        py = P(py)
        if len(items) >= 96 or time.monotonic() > deadline:
            return
        if (
            not py.is_absolute()
            or ".." in py.parts
            or (str(py).startswith("/home/") and home not in py.parents)
        ):
            return
        base = py.parent.parent
        try:
            if origin in ("registry", "default") and (
                not base.is_dir() or base.stat().st_uid not in (os.getuid(), 0)
            ):
                return
            if origin not in ("registered", "managed", "system") and not (
                py.is_symlink() or py.exists()
            ):
                return
            if str(py) in items and (items[str(py)]["trusted"] or not approved):
                return
            row = dict(
                name=label or base.name,
                path=str(py),
                origin=origin,
                kind=env_type(base, origin),
                trusted=False,
                validated=False,
                arch=platform.machine(),
                status="static",
            )
            items[str(py)] = row
            signature = inspect_path(str(py), approved)
            row.update(trusted=True, identity=w.digest(signature), status="executable")
            # Inventory is static. Even a trusted candidate is never executed here.
            versions = sorted(
                {
                    d.name[6:]
                    for d in islice((base / "lib").glob("python3.*"), 20)
                    if re.fullmatch(r"python3\.\d+", d.name) and d.is_dir()
                }
            )
            if len(versions) == 1:
                row["python_hint"] = versions[0]
            row["packages"], row["torch_cuda_hint"] = metadata(base, set(q.get("keys", FRAMEWORKS)))
        except (OSError, RuntimeError, w.Problem) as exc:
            if str(py) in items:
                items[str(py)].update(
                    status=getattr(exc, "code", "ENV_PERMISSION_DENIED"), reason=str(exc)
                )

    include(SYSTEM, "system", True, "system")
    for py in q.get("registered", []):
        include(py, "registered", True)
    cache = work / "managed-envs"
    if cache.is_dir():
        for entry in islice(cache.iterdir(), 128):
            if not re.fullmatch("[a-f0-9]{64}", entry.name):
                continue
            try:
                z = w.read(w.safe(entry / "ready"))
                if (
                    z.get("owner") == w.read(work / ".volume")["marker"]
                    and z.get("key") == entry.name
                    and not z.get("image")
                    and z["python"] == str(entry / "bin/python")
                ):
                    include(z["python"], "managed", True, "cache-" + entry.name[:12])
            except (OSError, ValueError, KeyError, w.Problem):
                continue

    def children(root, approved):
        try:
            readable_root(root)
            origin = "root" if approved else "default"
            include(root / "bin/python", origin, approved)
            for child in islice(root.iterdir(), 128):
                if len(items) >= 96 or time.monotonic() > deadline:
                    break
                if child.is_symlink():
                    continue
                include(child / "bin/python", origin, approved)
        except (OSError, RuntimeError, w.Problem) as exc:
            if approved:
                warnings.append(str(exc))

    for root in roots[:16]:
        children(P(root), True)
    registry = home / ".conda/environments.txt"
    if (
        registry.is_file()
        and not registry.is_symlink()
        and owner(registry)
        and registry.stat().st_size < 65536
    ):
        for line in islice(registry.read_text(errors="replace").splitlines(), 128):
            base = P(line.strip())
            if base.is_absolute() and (home in base.parents or home.name in base.parts[1:4]):
                include(base / "bin/python", "registry")
    for name in (
        "miniconda3",
        "anaconda3",
        "miniforge3",
        "mambaforge",
        "micromamba",
        ".local/share/mamba",
    ):
        include(home / name / "bin/python", "default")
        children(home / name / "envs", False)
    for name in (
        "envs",
        ".conda/envs",
        ".virtualenvs",
        ".local/share/uv/python",
        ".local/share/uv/tools",
        ".venvs",
    ):
        children(home / name, False)
    for name in ("MAMBA_ROOT_PREFIX", "UV_PYTHON_INSTALL_DIR", "WORKON_HOME", "CONDA_ENVS_PATH"):
        for path in os.environ.get(name, "").split(os.pathsep)[:4]:
            if path and home in P(path).parents:
                children(P(path) / "envs" if name == "MAMBA_ROOT_PREFIX" else P(path), False)
    if len(items) >= 96 or time.monotonic() > deadline:
        warnings.append("inventory limit reached; select an absolute path")
    return dict(
        items=sorted(items.values(), key=lambda x: (x["name"], x["path"])), warnings=warnings
    )


VERSION = "import sys,platform,json;print(json.dumps([platform.python_version(),platform.machine(),sys.base_prefix,sys.implementation.name]))"


def probe(py, keys, authorized=True):
    identity = inspect_path(py, authorized)
    try:
        cp = subprocess.run(
            [py, "-IBS", "-c", VERSION],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"CUDA_VISIBLE_DEVICES": "", "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            cwd="/",
            timeout=6,
        )
        if cp.returncode:
            raise ValueError(cp.stderr.decode(errors="replace")[-220:])
        version, arch, base, implementation = json.loads(cp.stdout)
    except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
        raise w.Problem("ENV_BROKEN", "cannot start " + py + ": " + str(exc))
    prefix = P(py).parent.parent
    minor = "python" + ".".join(version.split(".")[:2])
    dirs = [prefix / k / minor / "site-packages" for k in ["lib", "lib64"]]
    if prefix == P("/usr") or prefix == P("/usr/local"):
        dirs.extend(
            [P("/usr/lib/python3/dist-packages"), P("/usr/local/lib") / minor / "dist-packages"]
        )
    if (prefix / "pyvenv.cfg").is_file() and "include-system-site-packages = true" in (
        prefix / "pyvenv.cfg"
    ).read_text(errors="replace")[:8192].lower():
        dirs.extend(
            [P(base) / "lib" / minor / "site-packages", P("/usr/lib/python3/dist-packages")]
        )
    dirs = sites(dirs)
    packages = {}
    modules = set()
    files = []
    requested = {norm(k) for k in keys}
    for directory in dict.fromkeys(dirs):
        if not directory.is_dir():
            continue
        for entry in islice(directory.iterdir(), 12000):
            n = entry.name
            if n.endswith((".dist-info", ".egg-info")):
                m = re.match(r"(.+?)-([0-9][^/]*)\.(?:dist|egg)-info$", n)
                if not m or norm(m[1]) not in requested:
                    continue
                key = norm(m[1])
                file = entry / ("METADATA" if n.endswith(".dist-info") else "PKG-INFO")
                packages.setdefault(key, m[2])
                if file.is_file():
                    with file.open("rb") as stream:
                        block = stream.read(32768)
                    match = re.search(rb"(?m)^Version:\s*([^\r\n]+)", block)
                    if match:
                        packages[key] = match[1].decode(errors="replace").strip()
                    files.append([str(file), file.stat().st_mtime_ns, file.stat().st_size])
            elif n.split(".")[0] in keys and (entry.is_dir() or n.endswith((".so", ".py"))):
                modules.add(n.split(".")[0])
                target = entry / "__init__.py" if entry.is_dir() else entry
                if target.is_file():
                    files.append([str(target), target.stat().st_mtime_ns, target.stat().st_size])
    cuda = cuda_version(dirs)
    libs = {
        lib: any(
            (d / lib).exists()
            for d in [
                prefix / "lib",
                P("/usr/lib") / (arch + "-linux-gnu"),
                P("/lib64"),
                P("/usr/lib64"),
            ]
        )
        for lib in ("libstdc++.so.6", "libcuda.so.1", "libgomp.so.1")
    }
    executables = [
        key
        for key in ("accelerate", "deepspeed", "torchrun")
        if os.access(str(prefix / "bin" / key), os.X_OK)
    ]
    x = dict(
        launchers=executables,
        exe=py,
        python=version,
        arch=arch,
        implementation=implementation,
        packages=packages,
        modules=sorted(modules),
        torch_cuda=cuda,
        libs=libs,
        identity=w.digest(identity),
    )
    x["fingerprint"] = w.digest([x, sorted(files), [str(d) for d in dirs]])
    return x
