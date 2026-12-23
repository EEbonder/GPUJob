"""Remote probes and verified preparation. Compatible with worker Python 3.7+."""
import os, shutil, subprocess as sp, socket, platform, json, time, re, tarfile, io
from pathlib import Path as P
import worker as w


def capture(cmd, timeout=8):
    try:
        r = sp.run(
            cmd,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            timeout=timeout,
            stdin=sp.DEVNULL,
            env=dict(os.environ, CUDA_VISIBLE_DEVICES=""),
        )
        if not r.returncode:
            return r.stdout.decode(errors="replace").strip()
    except (OSError, sp.TimeoutExpired):
        pass
    return ""


def docker_status():
    brief = capture(["docker", "info", "--format", "{{json .}}"])
    if not brief:
        return dict(available=False, installed=bool(shutil.which("docker")), gpu_verified=False)
    data = json.loads(brief)
    path = P(data["DockerRootDir"])
    return dict(
        available=True,
        rootless=any("rootless" in k for k in data.get("SecurityOptions") or []),
        root=str(path),
        root_free=shutil.disk_usage(str(path)).free if os.access(str(path), os.R_OK) else None,
        nvidia="nvidia" in (data.get("Runtimes") or {}),
        gpu_verified=False,
    )


def inventory(root):
    disk = shutil.disk_usage(str(root))
    candidates = [str(P.home() / a / "bin/python") for a in ["miniconda3", "anaconda3", ".venv"]]
    candidates += ["/usr/bin/python3", "/usr/local/bin/python3"]
    try:
        devices = w.snapshot()
    except Exception:
        devices = None
    return dict(
        hostname=socket.gethostname(),
        uid=os.getuid(),
        cpu=platform.machine(),
        os=platform.system(),
        kernel=platform.release(),
        gpu=devices,
        driver=capture(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"]
        ).splitlines()[:1],
        python=[k for k in candidates if os.access(k, os.X_OK)],
        mount=w.mount(root),
        free=disk.free,
        writable=os.access(str(root), os.W_OK),
        inodes=os.statvfs(str(root)).f_favail,
        tools={
            k: bool(shutil.which(k))
            for k in ("rsync", "tmux", "findmnt", "srun", "qsub", "sbatch", "docker", "bwrap")
        },
        docker=docker_status(),
    )


def dispatch(root, q):
    op = q["op"]
    if op.startswith("env_"):
        return env_request(root, q)
    if op == "inventory":
        return inventory(root)
    if op == "map_cache":
        hits = []
        for k, sig in q["files"].items():
            w.need(re.fullmatch("[0-9a-f]{64}", sig[1]), "invalid cache key")
            blob = w.safe(root / "cache" / sig[1])
            if blob.is_file() and w.stamp(blob) == sig:
                hits.append(k)
        return dict(hits=hits)
    if op == "map_batch":
        return compare(root, q)
    if op == "map_view":
        return dict(
            available=bool(
                capture(
                    [
                        "bwrap",
                        "--ro-bind",
                        "/usr",
                        "/usr",
                        "--symlink",
                        "usr/lib",
                        "/lib",
                        "--symlink",
                        "usr/lib64",
                        "/lib64",
                        "--",
                        "/usr/bin/echo",
                        "ok",
                    ]
                )
            )
        )
    if op == "map_root":
        p = w.safe(P(q["path"]))
        w.need(
            p.is_dir()
            and len(p.parts) >= 3
            and p != P.home()
            and os.access(str(p), os.R_OK | os.X_OK)
            and p != root
            and p not in root.parents
            and root not in p.parents,
            "need readable, separate resource root",
            "RESOURCE",
        )
        return dict(path=str(p), mount=w.mount(p))
    raise w.Problem("INVALID", "unknown preparation operation")


def compare(root, q):
    base = w.safe(P(q["location"]["path"]))
    w.check_mount(base, q["location"]["mount"])
    w.need(
        base.is_dir() and os.access(str(base), os.R_OK | os.X_OK),
        "unavailable root " + str(base),
        "RESOURCE",
    )
    result = {}
    for k, expected in q["items"].items():
        p = base / w.rel(k)
        for parent in [p, *p.parents]:
            if parent == base:
                break
            w.need(not parent.is_symlink(), "linked resource path " + k, "PATH")
            if parent != p:
                w.need(not os.path.ismount(str(parent)), "nested mount " + k, "MOUNT")
        try:
            actual = w.stamp(p)
        except FileNotFoundError:
            w.check_mount(base, q["location"]["mount"])
            w.need(base.is_dir(), "lost root", "MOUNT")
            result[k] = "missing"
        except PermissionError:
            raise w.Problem("PERMISSION", "cannot read " + k)
        else:
            result[k] = "hit" if actual == expected else "conflict"
    return result


def routed(r, p, argv, env):
    route = p["route"]

    def expand(x):
        return x.replace("{code}", str(w.project_dir(r, p)))

    if route["paths"]:
        path = r / "tmp/gpujob-paths.json"
        w.write(path, {k: expand(v) for k, v in route["paths"].items()})
        env["GPUJOB_PATHS"] = str(path)

    def adapt(obj):
        if isinstance(obj, list):
            return list(map(adapt, obj))
        if isinstance(obj, dict):
            return {k: adapt(v) for k, v in obj.items()}
        if isinstance(obj, str) and obj in route["aliases"]:
            return expand(route["aliases"][obj])
        return obj

    for key, src in route["configs"].items():
        d = r / "tmp/.gpujob-configs"
        d.mkdir(exist_ok=True)
        w.write(d / (w.digest(key) + ".json"), adapt(w.read(w.project_dir(r, p) / w.rel(src))))
    if route["hard"] and not p.get("image"):
        w.need(
            p["python"].startswith("/usr/") and not p["cards"],
            "mount view needs system CPU Python or a prepared container",
            "VIEW",
        )
        cmd = [
            "bwrap",
            "--die-with-parent",
            "--ro-bind",
            "/usr",
            "/usr",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
        ]
        for k in ("bin", "lib", "lib64", "sbin"):
            if os.path.islink("/" + k):
                cmd += ["--symlink", "usr/" + k, "/" + k]
            elif os.path.isdir("/" + k):
                cmd += ["--ro-bind", "/" + k, "/" + k]
        for k in ("files", "tmp", "cache"):
            cmd += ["--bind", str(r / k), str(r / k)]
        for old, path in route["hard"].items():
            cmd += ["--ro-bind", expand(path), old]
        for path in route["paths"].values():
            if not path.startswith("{code}"):
                cmd += ["--ro-bind", path, path]
        return cmd + ["--chdir", str(r / "files" / p["cwd"]), "--"] + argv
    return argv


# Inspect metadata without importing training frameworks or evaluating their setup scripts.
INSPECT = r"""
import sys,os,sysconfig,platform,json,hashlib,re,importlib.util
from pathlib import Path
packages={};editable=[];ext=[];conda={}
paths=sysconfig.get_paths()
for d in {paths["purelib"],paths["platlib"],*sys.path}:
 if not d or not Path(d).is_dir():continue
 for meta in Path(d).glob("*.dist-info/METADATA"):
  name=version=None
  with meta.open(errors='replace') as fp:
   for line in fp:
    if line.startswith("Name: "):name=re.sub("[-_.]+","-",line[6:].strip()).lower()
    if line.startswith("Version: "):version=line[9:].strip()
    if name and version:break
  if not name or not version:continue
  packages[name]=version
  u=meta.parent/"direct_url.json"
  if u.is_file() and json.loads(u.read_text()).get("dir_info",{}).get("editable"):editable.append(name)
  wheel=meta.parent/"WHEEL"
  if wheel.is_file() and "root-is-purelib: false" in wheel.read_text().lower():ext.append(name)
for d in (Path(sys.prefix)/'conda-meta').glob("*.json"):
 v=json.loads(d.read_text());conda[v["name"]]=[v.get("version"),v.get("build")]
libs={}
for l in ('libstdc++.so.6','libc.so.6','libcuda.so.1','libgomp.so.1'):
 libs[l]=any((Path(base)/l).exists() for base in [sys.prefix+"/lib","/lib64","/usr/lib64","/usr/lib/"+str(sysconfig.get_config_var("MULTIARCH"))])
tv=Path(paths["purelib"])/'torch/version.py'
cuda=None
if tv.is_file():
 m=re.search(r"(?m)^cuda[^=]*=\s*['\"]([^'\"]+)",tv.read_text())
 if m:cuda=m.group(1)
print(json.dumps(dict(python=platform.python_version(),implementation=platform.python_implementation(),prefix=sys.prefix,venv=sys.base_prefix!=sys.prefix,
 abi=sysconfig.get_config_var("SOABI"),arch=platform.machine(),os=platform.system(),libc=platform.libc_ver(),libs=libs,packages=packages,extensions=sorted(set(ext)),editable=sorted(set(editable)),conda=conda,torch_cuda=cuda,
 ensurepip=bool(importlib.util.find_spec("ensurepip")),site=paths["purelib"])))
"""


def inspect_python(py):
    exe = shutil.which(py)
    w.need(exe and os.path.isfile(exe), "missing interpreter " + py, "ENV")
    text = capture([exe, "-I", "-B", "-c", INSPECT], 40)
    w.need(text, "cannot inspect interpreter " + py, "ENV")
    x = json.loads(text.splitlines()[-1])
    x["exe"] = exe
    x["fingerprint"] = w.digest(x)
    return x


def measure(path):
    return sum(
        (P(d) / f).lstat().st_blocks * 512 for d, _, files in os.walk(str(path)) for f in files
    )


def run_tool(cmd, cwd, msg):
    env = {
        "HOME": str(cwd),
        "TMPDIR": str(cwd),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PIP_CONFIG_FILE": os.devnull,
        "CUDA_VISIBLE_DEVICES": "",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = sp.run(
        cmd, stdout=sp.PIPE, stderr=sp.STDOUT, env=env, stdin=sp.DEVNULL, timeout=600, cwd=str(cwd)
    )
    w.need(not result.returncode, msg + " (rc " + str(result.returncode) + ")", "BUILD")
    return result.stdout.decode(errors="replace")


def prelaunch(root, plan):
    runtime = plan.get("environment")
    if not runtime:
        return
    if "probe_keys" in runtime:
        import envscan

        try:
            if runtime.get("cache_key"):
                env_request(root, dict(op="env_native_cache", key=runtime["cache_key"]))
            actual = envscan.probe(plan["python"], runtime["probe_keys"], runtime["authorized"])
        except w.Problem as exc:
            raise w.Problem("ENV_CHANGED", str(exc))
        w.need(
            actual["fingerprint"] == runtime["fingerprint"],
            "selected interpreter or dependencies changed; inspect before resubmitting",
            "ENV_CHANGED",
        )
        return
    if runtime["method"] in ("docker", "pack", "rebuild"):
        ready = w.read(w.safe(root / "managed-envs" / runtime["fingerprint"] / "ready"))
        w.need(
            ready["owner"] == w.read(root / ".volume")["marker"]
            and ready["key"] == runtime["fingerprint"],
            "stale environment",
            "IDENTITY",
        )
        if plan.get("image"):
            w.need(ready["image"] == plan["image"], "image mismatch", "ENV")
            return
        expected = ready["identity"]
    else:
        expected = runtime["fingerprint"]
    w.need(
        inspect_python(plan["python"])["fingerprint"] == expected,
        "interpreter changed after planning",
        "ENV",
    )


def validate(py, recipe):
    info = inspect_python(py)
    for name, v in recipe["pins"].items():
        w.need(
            info["packages"].get(name) == v,
            "missing or incompatible " + name + "==" + v,
            "DEPENDENCY",
        )
    if recipe["imports"]:
        # Only import explicitly declared modules from the prepared environment.
        mods = recipe["imports"]
        w.need(all(re.fullmatch(r"[a-zA-Z_]\w*", x) for x in mods), "invalid module names")
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            run_tool(
                [
                    py,
                    "-I",
                    "-B",
                    "-c",
                    "import importlib,sys;[importlib.import_module(m) for m in sys.argv[1:]]",
                    *mods,
                ],
                P(tmp),
                "import or native library check failed: " + ",".join(mods),
            )
    return info["fingerprint"]


def env_request(root, q):
    op = q["op"]
    if op in ("env_catalog", "env_root", "env_probe"):
        import envscan

        if op == "env_catalog":
            return envscan.catalog(root, q)
        if op == "env_root":
            return dict(path=envscan.readable_root(P(q["path"])))
        return envscan.probe(q["python"], q["keys"], q["authorized"])
    if op == "env_native_cache":
        key = q["key"]
        w.need(re.fullmatch("[a-f0-9]{64}", key), "invalid cache id")
        folder = w.safe(root / "managed-envs" / key)
        m = w.read(w.safe(folder / "ready"))
        w.need(
            m["key"] == key
            and m["owner"] == w.read(root / ".volume")["marker"]
            and m["python"] == str(folder / "bin/python"),
            "wrong cache identity",
            "IDENTITY",
        )
        w.need(
            inspect_python(m["python"])["fingerprint"] == m["identity"],
            "cache changed",
            "ENV_CHANGED",
        )
        w.verify(folder, m["content"])
        return dict(key=key)
    if op == "env_inspect":
        return inspect_python(q["python"])
    if op == "env_docker":
        return docker_status()
    cache = w.safe(root / "managed-envs")
    if op == "env_cache":
        return {
            p.name: dict(
                {k: v for k, v in w.read(p / "ready").items() if k not in ("owner", "content")},
                disk_bytes=measure(p),
            )
            for p in cache.glob("*")
            if re.fullmatch("[a-f0-9]{64}", p.name) and (p / "ready").is_file()
        }
    key = q["key"]
    w.need(re.fullmatch("[a-f0-9]{64}", key), "invalid environment key")
    dest = w.safe(cache / key)
    if op == "env_drop":
        with w.lock(root / "locks" / ("env-" + key)):
            marker = w.read(dest / "ready")
            w.need(
                marker["key"] == key
                and marker["owner"] == w.read(root / ".volume")["marker"]
                and not marker.get("image"),
                "cache identity or image retention",
                "IDENTITY",
            )
            w.no_mounts(dest)
            w.need(shutil.rmtree.avoids_symlink_attacks, "unsafe removal")
            shutil.rmtree(str(dest))
        return dict(removed=key)
    recipe = q["recipe"]
    w.need(key == w.digest(recipe), "environment fingerprint mismatch")
    if (dest / "ready").is_file():
        info = w.read(dest / "ready")
        w.need(
            info["key"] == key and info["owner"] == w.read(root / ".volume")["marker"],
            "invalid environment marker",
            "IDENTITY",
        )
        if info.get("image"):
            w.need(
                capture(["docker", "image", "inspect", "--format", "{{.Id}}", info["image"]])
                == info["image"],
                "cached image unavailable",
                "ENV",
            )
        else:
            w.need(
                inspect_python(info["python"])["fingerprint"] == info["identity"],
                "cached interpreter changed",
                "ENV",
            )
            w.verify(dest, info["content"])
        return {k: v for k, v in info.items() if k not in ("owner", "content")}
    if op == "env_lookup":
        return dict(ready=False)
    cache.mkdir(exist_ok=True)
    incoming = w.safe(cache / (".incoming-" + key))
    with w.lock(root / "locks" / ("env-" + key), True):
        if (dest / "ready").exists():
            return env_request(root, dict(q, op="env_lookup"))
        w.capacity(root, recipe["peak"], q["reserve"])
        incoming.mkdir(exist_ok=True)
        if op == "env_begin":
            return dict(upload=str(incoming))
        w.need(op == "env_build", "unknown env operation")
        w.need(
            w.tree(incoming) == recipe["payload"],
            "unexpected or incomplete environment payload",
            "CHECKSUM",
        )
        if dest.exists() and not (dest / "ready").exists():
            w.need(
                (dest / ".building").is_file()
                and w.read(dest / ".building")
                == dict(key=key, owner=w.read(root / ".volume")["marker"]),
                "unverified incomplete cache",
                "IDENTITY",
            )
            os.rename(str(dest), str(cache / (".interrupted-" + key + "-" + os.urandom(6).hex())))
        temp = cache / (".build-" + key + "-" + os.urandom(6).hex())
        temp.mkdir()
        py = str(temp / "bin/python")
        started = time.monotonic()
        info = dict(
            key=key,
            owner=w.read(root / ".volume")["marker"],
            ready=True,
            method=recipe["method"],
            python=str(dest / "bin/python"),
        )
        try:
            if recipe["method"] == "docker":
                info.update(python="python", image=docker_build(recipe, incoming, temp))
            else:
                base = recipe["base"]
                w.need(
                    inspect_python(base)["fingerprint"] == recipe["platform"],
                    "target builder changed",
                    "ENV",
                )
                cmd = [base, "-I", "-B", "-m", "venv", "--without-pip", str(temp)]
                run_tool(cmd, temp, "cannot create isolated venv")
                if recipe["method"] == "pack":
                    site = P(inspect_python(py)["site"])
                    w.need(temp in site.parents, "invalid site-packages")
                    for k in recipe["payload"]:
                        w.copy(incoming / k, site / k)
                elif recipe["pins"]:
                    run_tool(
                        [py, "-I", "-B", "-m", "ensurepip", "--default-pip"],
                        temp,
                        "need Python with ensurepip",
                    )
                    run_tool(
                        [
                            py,
                            "-I",
                            "-B",
                            "-m",
                            "pip",
                            "--isolated",
                            "install",
                            "--no-index",
                            "--disable-pip-version-check",
                            "--no-cache-dir",
                            "--no-compile",
                            "--only-binary=:all:",
                            "--find-links",
                            str(incoming),
                            *[k + "==" + v for k, v in recipe["pins"].items()],
                        ],
                        temp,
                        "offline wheels missing or incompatible",
                    )
                    run_tool(
                        [py, "-I", "-B", "-m", "pip", "--isolated", "check"],
                        temp,
                        "dependency conflict",
                    )
                validate(py, recipe)
                for f in (temp / "bin").iterdir():
                    if not f.is_symlink() and f.is_file() and f.stat().st_size < 1048576:
                        b = f.read_bytes()
                        if str(temp).encode() in b:
                            f.write_bytes(b.replace(str(temp).encode(), str(dest).encode()))
            w.need(not dest.exists(), "existing incomplete environment; inspect cache", "CONFLICT")
            w.write(temp / ".building", dict(key=key, owner=w.read(root / ".volume")["marker"]))
            os.rename(str(temp), str(dest))
            if not info.get("image"):
                info["identity"] = validate(info["python"], recipe)
                info["content"] = {
                    str(f.relative_to(dest)): w.stamp(f)
                    for loc, _, names in os.walk(str(dest))
                    for name in names
                    if not (P(loc) / name).is_symlink()
                    for f in [P(loc) / name]
                    if name != ".building"
                }
            info.update(seconds=round(time.monotonic() - started, 4), bytes=measure(dest))
            w.write(dest / "ready", info)
            (dest / ".building").unlink()
            w.flushdir(cache)
        except Exception:
            if dest.exists() and not (dest / "ready").exists() and not temp.exists():
                os.rename(str(dest), str(temp))
            raise
        finally:
            if temp.exists() and shutil.rmtree.avoids_symlink_attacks:
                w.no_mounts(temp)
                shutil.rmtree(str(temp))
        if (
            (dest / "ready").is_file()
            and w.tree(incoming) == recipe["payload"]
            and shutil.rmtree.avoids_symlink_attacks
        ):
            w.no_mounts(incoming)
            shutil.rmtree(str(incoming))
    return env_request(root, dict(q, op="env_lookup"))


def docker_build(recipe, payload, tmp):
    cfg = docker_status()
    w.need(
        cfg.get("rootless") and cfg.get("root_free", 0) and cfg["root_free"] > recipe["peak"],
        "need existing rootless Docker with space",
        "DOCKER",
    )
    base = recipe["image"]
    w.need(re.fullmatch("[A-Za-z0-9./_-]+@sha256:[0-9a-f]{64}", base), "pin image digest")
    arch = capture(["docker", "image", "inspect", "--format", "{{.Architecture}}", base])
    w.need(
        arch == {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine()),
        "need locally available pinned native image",
        "DOCKER",
    )
    with (tmp / "build.tar").open("wb") as output:
        with tarfile.open(fileobj=output, mode="w") as arc:
            blob = recipe["dockerfile"].encode()
            item = tarfile.TarInfo("Dockerfile")
            item.size = len(blob)
            arc.addfile(item, io.BytesIO(blob))
            for k in recipe["payload"]:
                w.need(re.fullmatch("[A-Za-z0-9_+.-]+\\.whl", k), "wheel filenames only")
                arc.add(str(payload / k), "wheels/" + k, recursive=False)
    with (tmp / "build.tar").open("rb") as stream:
        r = sp.run(
            [
                "docker",
                "build",
                "--network=none",
                "--pull=false",
                "--rm",
                "--force-rm",
                "--iidfile",
                str(tmp / "iid"),
                "-",
            ],
            stdin=stream,
            stdout=sp.DEVNULL,
            stderr=sp.DEVNULL,
            timeout=1200,
        )
    w.need(r.returncode == 0, "offline image build failed", "DOCKER")
    image = (tmp / "iid").read_text().strip()
    w.need(re.fullmatch("sha256:[a-f0-9]{64}", image), "unexpected image identity")
    return image


def docker_argv(r, p, env, argv):
    name = "gpujob-" + p["id"]
    cmd = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--label",
        "gpujob.job=" + p["id"],
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "0:0",
        "--shm-size",
        "256m",
        "--workdir",
        str(r / "files" / p["cwd"]),
    ]
    # A rootless daemon maps container uid 0 to the unprivileged host account.
    w.need(docker_status().get("rootless"), "rootless Docker required", "DOCKER")
    if p["uuids"]:
        cmd += ["--gpus", '"device=' + ",".join(p["uuids"]) + '"']
    binds = {str(r / k): str(r / k) for k in ("files", "tmp", "cache")}
    for x in p["resources"].values():
        binds[x["path"]] = x["path"]
    for src in p["route"]["paths"].values():
        if not src.startswith("{code}"):
            binds[src] = src
    for dst, src in p["route"]["hard"].items():
        binds[dst] = src.replace("{code}", str(r / "files"))
    for dst, src in binds.items():
        path = w.safe(P(src))
        w.need(
            "," not in src + dst
            and path not in (P.home(), P("/"))
            and path not in P.home().parents
            and not stat_socket(path),
            "unsafe container mount",
        )
        rw = src in [str(r / k) for k in ("files", "tmp", "cache")]
        cmd += ["--mount", "type=bind,src=" + src + ",dst=" + dst + ("" if rw else ",readonly")]
    for k, v in env.items():
        if k != "PATH":
            cmd += ["-e", k + "=" + v]
    return cmd + [p["image"], *argv]


def stat_socket(p):
    return not (p.is_dir() or p.is_file())


def container(name, action):
    ident = "gpujob-" + name
    if (
        capture(["docker", "inspect", "--format", '{{index .Config.Labels "gpujob.job"}}', ident])
        == name
    ):
        if action == "stop":
            capture(["docker", "stop", "-t", "5", ident], 15)
        if action == "pids":
            return {
                int(v.strip())
                for v in capture(["docker", "top", ident, "-eo", "pid"]).splitlines()
                if v.strip().isdigit()
            }
        if action == "wait":
            while capture(["docker", "inspect", "--format", "{{.State.Running}}", ident]) == "true":
                time.sleep(1)
    return set()
