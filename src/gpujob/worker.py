"""Standalone Linux worker. No imports from user projects or controller modules."""
import csv
import ctypes
import fcntl
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess as sp
import threading
import sys
import time
from pathlib import Path as P

os.umask(0o077)
HERE = P(__file__).resolve().parent
BOOT = P("/proc/sys/kernel/random/boot_id").read_text().strip()
ID = r"[0-9a-f]{32}"


class Problem(Exception):
    def __init__(self, code, msg):
        self.code = code
        super().__init__(str(msg))


def need(ok, msg, code="INVALID"):
    if not ok:
        raise Problem(code, msg)


def encoded(x):
    return json.dumps(
        x, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(x):
    return hashlib.sha256(encoded(x)).hexdigest()


def read(p):
    with open(str(p), encoding="utf8") as f:
        return json.load(f)


def flushdir(p):
    fd = os.open(str(p), os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(p, x):
    p = P(p)
    part = p.with_name(".write-" + secrets.token_hex(10))
    with part.open("xb") as f:
        f.write(encoded(x) + b"\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(str(part), str(p))
    flushdir(p.parent)


def rel(k):
    need(
        isinstance(k, str)
        and k
        and not re.search(r"[\x00-\x1f\\]", k)
        and not {"", "..", "."}.intersection(k.split("/")),
        "unsafe relative path " + str(k),
        "PATH",
    )
    return k


def safe(p):
    p = P(p)
    need(
        p.is_absolute() and p.resolve() == p and not p.is_symlink(),
        "link or escape: " + str(p),
        "PATH",
    )
    return p


def mount(p):
    """Identify the enclosing mount, not just the existence of a directory."""
    p = safe(p)
    found = []
    for line in P("/proc/self/mountinfo").read_text().splitlines():
        a, b = line.split(" - ", 1)
        m = P(re.sub(r"\\([0-7]{3})", lambda v: chr(int(v[1], 8)), a.split()[4]))
        if p == m or m in p.parents:
            fs, src = b.split()[:2]
            found.append((len(m.parts), str(m), fs, src, a.split()[3]))
    need(found, "no enclosing mount", "MOUNT")
    _, target, fs, src, sub = max(found)
    uuid = (
        sp.run(["findmnt", "-nro", "UUID", "-T", target], stdout=sp.PIPE, stderr=sp.DEVNULL)
        .stdout.decode()
        .strip()
    )
    return [target, fs, uuid or src, sub]


def check_mount(path, expected):
    actual = mount(path)
    # A sandbox can bind the exact subtree back at its original path.
    # Keep the original volume check and reject binds to a sibling or other device.
    base = P(expected[0])
    bound = P(actual[0])
    if (
        base in bound.parents
        and actual[1] == expected[1]
        and P(actual[3]) == P(expected[3]) / bound.relative_to(base)
        and mount(base) == expected
        and base.stat().st_dev == bound.stat().st_dev
    ):
        return
    # A sandboxed submitter can see an additional bind that the host
    # collector does not. Match the exact device AND filesystem subpath.
    if (
        bound in base.parents
        and expected[1:3] == actual[1:3]
        and actual[2]
        and (actual[2].startswith("/dev/") or re.fullmatch(r"[0-9a-fA-F-]{8,}", actual[2]))
        and P(expected[3]) == P(actual[3]) / base.relative_to(bound)
        and mount(base) == actual
        and base.stat().st_dev == bound.stat().st_dev
    ):
        return
    need(
        actual == expected,
        "expected mount "
        + expected[0]
        + " for "
        + str(path)
        + ", found "
        + actual[0]
        + ". Restore the original volume first",
        "MOUNT",
    )


def work_info(work, root_ok=False):
    """Probe an exact destination. Never create its parent on a missing mount."""
    w = safe(P(work).expanduser())
    parent = w.parent
    need(parent.is_dir(), "missing parent or mount: " + str(parent), "MOUNT")
    m = mount(parent)
    st = parent.stat()
    space = shutil.disk_usage(str(parent))
    fs = os.statvfs(str(parent))
    system = st.st_dev == P("/").stat().st_dev or m[0] == "/"
    writable = os.access(str(parent), os.W_OK | os.X_OK) and not fs.f_flag & os.ST_RDONLY
    existing = (w / ".volume").is_file()
    error = ""
    if st.st_dev != P(m[0]).stat().st_dev or system and not root_ok:
        error = "MOUNT"
    elif w.exists() or len(w.parts) < 3 or w == P.home() or w in P.home().parents:
        error = "CONFLICT"
    elif not writable or st.st_uid not in (0, os.getuid()):
        error = "PERMISSION"
    elif any(
        (d / ".volume").exists() or (d / ".git").exists() or (d / "gpujob.toml").exists()
        for d in (parent, *parent.parents)
    ):
        error = "CONFLICT"
    elif space.free <= 8 * 2**30 or (fs.f_files and fs.f_favail < 64):
        error = "SPACE"
    return dict(
        parent=str(parent),
        path=str(w),
        host=socket.gethostname(),
        mount=m,
        device=st.st_dev,
        writable=writable,
        system=system,
        existing=existing,
        free=space.free,
        used_percent=round(space.used * 100 / max(1, space.total), 1),
        inodes=fs.f_favail,
        error=error,
        identity=digest([str(w), m, st.st_dev, st.st_ino, os.getuid(), socket.gethostname()]),
    )


def work_options(program, path=None, default=None, root_ok=False):
    """Bounded lookup of personal locations only, no enumeration of user directories."""
    import pwd

    account = pwd.getpwuid(os.getuid()).pw_name
    paths = [path] if path else [default or P.home() / (program + "-work")]
    if not path:
        for row in P("/proc/self/mountinfo").read_text().splitlines():
            prefix, fs = row.split(" - ", 1)
            if fs.split()[0] not in ("xfs", "ext4", "btrfs", "zfs", "lustre"):
                continue
            m = P(prefix.split()[4])
            if (
                m == P("/")
                or len(m.parts) > 4
                or set(m.parts).intersection(
                    {"home", "run", "proc", "sys", "dev", "etc", "tmp", "usr", "var"}
                )
            ):
                continue
            base = m / account
            if base.is_dir() and not base.is_symlink() and base.stat().st_uid == os.getuid():
                paths.append(base / (program + "-work"))
            if len(paths) >= 12:
                break
    options = []
    for candidate in dict.fromkeys(map(str, paths)):
        try:
            options.append(work_info(candidate, root_ok))
        except (Problem, OSError) as e:
            if path:
                raise
            options.append(dict(path=candidate, error=getattr(e, "code", "PATH")))
    valid = [x for x in options if not x["error"]]
    recommended = valid[0]["path"] if valid else None
    quota = None
    if shutil.which("quota"):
        try:
            r = sp.run(["quota", "-s"], timeout=2, stdout=sp.PIPE, stderr=sp.DEVNULL)
            if r.returncode == 0:
                quota = r.stdout.decode(errors="replace").strip()[:512] or None
        except (OSError, sp.TimeoutExpired):
            pass
    return dict(
        host=socket.gethostname(),
        account=account,
        choices=options,
        recommended=recommended,
        quota=quota,
    )


def initialize(work, cluster, root_ok=False, identity=None):
    info = work_info(work, root_ok)
    w = P(info["path"])
    need(not identity or identity == info["identity"], "mount, account or parent changed", "MOUNT")
    need(
        not info["error"],
        "choose another dedicated work path: " + str(w) + " (check mount, owner and 8 GiB reserve)",
        info["error"],
    )
    m = info["mount"]
    # Pin the checked parent across mkdir. A lost mount cannot redirect it to /.
    fd = os.open(str(w.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        need(
            os.fstat(fd).st_dev == info["device"]
            and os.path.samestat(os.fstat(fd), w.parent.stat()),
            "work parent changed",
            "MOUNT",
        )
        check_mount(w.parent, m)
        os.mkdir(w.name, mode=0o700, dir_fd=fd)
    finally:
        os.close(fd)
    check_mount(w, m)
    need(w.stat().st_dev == info["device"], "work volume changed", "MOUNT")
    marker = secrets.token_hex(16)
    write(w / ".volume", dict(cluster=cluster, marker=marker))
    for k in ("jobs", "receipts", "locks", "tmp", "cache", "resources", "pending", "submissions"):
        (w / k).mkdir(mode=0o700)
    return dict(
        work=str(w),
        cluster=cluster,
        marker=marker,
        mount=m,
        uid=os.getuid(),
        host=socket.gethostname(),
    )


def guard(c):
    w = safe(c["work"])
    check_mount(w, c["mount"])
    need(
        os.getuid() == c["uid"] and socket.gethostname() == c["host"],
        "wrong host or user",
        "IDENTITY",
    )
    need(
        (w / ".volume").is_file()
        and read(safe(w / ".volume")) == dict(cluster=c["cluster"], marker=c["marker"]),
        "volume marker missing or changed at " + str(w),
        "MOUNT",
    )
    need(
        w.stat().st_uid == os.getuid() and not w.stat().st_mode & 0o077,
        "workspace must be private",
        "IDENTITY",
    )
    return w


def capacity(w, n, reserve):
    free = shutil.disk_usage(str(w)).free
    need(
        n + reserve < free and os.statvfs(str(w)).f_favail > 200,
        "need %d bytes incl. reserve, available %d at %s" % (n + reserve, free, w),
        "SPACE",
    )
    return free


def signature(p):
    st = safe(p).stat()
    need(stat.S_ISREG(st.st_mode), "expected regular file " + str(p), "PATH")
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def stamp(p):
    st = signature(p)
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    need(signature(p) == st, "file changed during read: " + str(p), "CHANGED")
    return [st[2], h.hexdigest()]


def lock(p, wait=False):
    f = safe(p).open("a+b")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        f.close()
        raise Problem("BUSY", "lock in use: " + p.name)
    return f


def copy(src, dst):
    """Reflink where supported, otherwise one independent copy. Never hardlink."""
    signature(src)
    safe(dst).parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / (".copy-" + secrets.token_hex(8))
    try:
        with src.open("rb") as a, tmp.open("xb") as b:
            try:
                fcntl.ioctl(b.fileno(), 0x40049409, a.fileno())
            except OSError:
                shutil.copyfileobj(a, b, 1024 * 1024)
            b.flush()
            os.fsync(b.fileno())
        tmp.chmod(0o700 if os.access(str(src), os.X_OK) else 0o600)
        os.replace(str(tmp), str(dst))
    finally:
        if tmp.exists():
            tmp.unlink()


def walk(root):
    def fail(e):
        raise e

    root = safe(root)
    if root.is_file():
        yield root
        return
    need(root.is_dir(), "missing " + str(root), "MISSING")
    for base, dirs, files in os.walk(str(root), onerror=fail):
        for d in dirs:
            child = P(base) / d
            need(
                not child.is_symlink() and not os.path.ismount(str(child)),
                "unexpected link/mount " + str(child),
                "PATH",
            )
        for name in files:
            p = P(base) / name
            signature(p)
            yield p


def tree(root, subset=None):
    if subset is None:
        return {str(p.relative_to(root)): stamp(p) for p in walk(root)}
    return {rel(k): stamp(root / k) for k in subset}


def verify(root, files):
    for k, v in files.items():
        need(stamp(root / rel(k)) == v, "checksum mismatch " + k, "CHECKSUM")


def verify_resource(w, x, strict, save=True):
    root = safe(x["path"])
    check_mount(root, x["mount"])
    need(
        root.is_dir() and root != w and root not in w.parents,
        "resource unavailable: " + str(root),
        "RESOURCE",
    )
    need(
        w not in root.parents or w / "resources" in root.parents,
        "invalid resource location",
        "RESOURCE",
    )
    cache = w / "cache" / ("verified-" + digest([str(root), x["version"]]))
    old = read(cache) if not strict and cache.is_file() else {}
    current = {}
    for k, v in x["files"].items():
        p = root / rel(k)
        key = signature(p)
        if old.get(k) != key:
            actual = stamp(p)
            need(
                actual[1] == v[1] and v[0] in (None, actual[0]), "resource drift: " + k, "CHECKSUM"
            )
        current[k] = key
    if save:
        write(cache, current)
    return str(root)


def smi(arg):
    r = sp.run(
        ["nvidia-smi", arg, "--format=csv,noheader,nounits"],
        stdout=sp.PIPE,
        stderr=sp.PIPE,
        timeout=10,
    )
    need(not r.returncode, "nvidia-smi failed", "GPU")
    return list(csv.reader(r.stdout.decode().splitlines(), skipinitialspace=True))


def observe():
    if not shutil.which("nvidia-smi"):
        return []
    rows = smi(
        "--query-gpu=index,uuid,name,memory.used,memory.total,utilization.gpu,temperature.gpu,compute_mode,mig.mode.current,ecc.errors.uncorrected.volatile.total"
    )
    apps = smi("--query-compute-apps=gpu_uuid,pid")
    g = []
    for i, u, name, used, total, util, temp, mode, mig, ecc in rows:
        ps = [int(pid) for uid, pid in apps if uid == u]
        healthy = (
            mode == "Default"
            and mig in ("Disabled", "[N/A]", "N/A")
            and ecc in ("0", "[N/A]", "N/A")
            and int(temp) < 85
        )
        mask = os.getenv("CUDA_VISIBLE_DEVICES")
        allowed = mask is None or i in mask.split(",") or u in mask.split(",")
        state = (
            "restricted"
            if not allowed
            else "health"
            if not healthy
            else "busy"
            if ps or int(used) > 64 or int(util) > 0
            else "idle"
        )
        g.append(
            dict(
                index=int(i),
                uuid=u,
                name=name,
                used=int(used),
                total=int(total),
                util=int(util),
                state=state,
                pids=ps,
            )
        )
    need(
        len({v["uuid"] for v in g}) == len(rows) and [v["index"] for v in g] == list(range(len(g))),
        "incomplete inventory",
        "GPU",
    )
    return g


def snapshot():
    result = observe()
    for v in result:
        v["processes"] = len(v.pop("pids"))
    return result


def birth(pid):
    try:
        return P("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def living(proof):
    return (
        bool(proof.get("birth")) and proof["boot"] == BOOT and proof["birth"] == birth(proof["pid"])
    )


def descendants(pid):
    ps = set()
    for task in P("/proc/%s/task" % pid).glob("*"):
        try:
            ids = (task / "children").read_text().split()
        except OSError:
            continue
        for i in ids:
            ps.add(int(i))
            ps.update(descendants(int(i)))
    return ps


def master_port(w):
    for _ in range(20):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            try:
                handle = lock(w / "locks" / ("port-%d" % (port % 256)))
            except Problem:
                continue
            return port, handle
    raise Problem("BUSY", "no rendezvous port")


def project_dir(root, p):
    return safe(p["direct"]) if p.get("direct") else root / "files"


def output_dir(root, p, k):
    if p.get("direct"):
        t = p["destinations"][rel(k)]
        path = safe(t["path"])
        check_mount(path, t["mount"])
        return path
    return safe(root / "files" / rel(k))


def local_files(r, p):
    for k in p["outputs"]:
        out = output_dir(r, p, k)
        if out.exists():
            for path in walk(out):
                key = rel(k + "/" + str(path.relative_to(out)))
                yield key, path


def command(plan, root, port):
    values = {
        "output": str(output_dir(root, plan, plan["outputs"][0]))
        if plan.get("direct")
        else str(root / "files" / plan["outputs"][0]),
        "code": str(project_dir(root, plan)),
        "gpus": str(len(plan["cards"])),
        "python": plan["python"],
        "job_id": plan["id"],
        "tmp": str(root / "tmp"),
        "cache": str(root / "cache"),
        "port": str(port),
    }
    values.update({"resource." + k: v["path"] for k, v in plan["resources"].items()})
    values.update(
        {
            "input."
            + k: plan.get("direct_inputs", {}).get(k, str(root / "files" / ".gpujob-inputs" / k))
            for k in plan.get("input_names", [])
        }
    )

    def expand(x):
        if not plan.get("direct"):
            flag, sep, path = x.partition("=") if x.startswith("--") and "=" in x else ("", "", x)
            for key, dst in plan.get("destinations", {}).items():
                if path == dst["path"] or path.startswith(dst["path"] + "/"):
                    return flag + sep + str(root / "files" / key) + path[len(dst["path"]) :]
        return re.sub(
            r"\{(code|output|gpus|python|job_id|tmp|cache|port|(?:input|resource)\.[\w.-]+)\}",
            lambda m: values[m[1]],
            x,
        )

    argv = [expand(s) for s in plan["argv"]]
    if plan["launcher"] == "torchrun":
        need(plan["cards"], "torchrun needs GPUs")
        argv = [
            plan["python"],
            "-m",
            "torch.distributed.run",
            "--nnodes=1",
            "--nproc-per-node=" + values["gpus"],
            "--master-addr=127.0.0.1",
            "--master-port=" + str(port),
        ] + argv
    elif plan["launcher"] == "python":
        argv = [plan["python"]] + argv
    elif plan["launcher"] == "bash":
        argv = ["/bin/bash"] + argv
    elif argv[0] in ("python", "python3"):
        argv[0] = plan["python"]
    return argv, {k: expand(v) for k, v in plan["env"].items()}


def monitor(w, r, p, proof, port):
    need(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0, "cannot supervise children")
    argv, custom = command(p, r, port)
    env = dict(
        PATH=str(P(p["python"]).parent) + ":/usr/local/bin:/usr/bin:/bin",
        LANG="C.UTF-8",
        LC_ALL="C.UTF-8",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        PYTHONUNBUFFERED="1",
        HF_HUB_OFFLINE="1",
        WANDB_MODE="offline",
    )
    env.update(custom)
    # Private project overrides are literal strings, never path or template expressions.
    env.update(p.get("literal_vars", {}))
    for key in (
        "HOME",
        "HF_HOME",
        "TORCH_HOME",
        "TORCH_EXTENSIONS_DIR",
        "CUDA_CACHE_PATH",
        "TRITON_CACHE_DIR",
        "XDG_CACHE_HOME",
        "WANDB_DIR",
        "MPLCONFIGDIR",
        "TORCHINDUCTOR_CACHE_DIR",
    ):
        path = r / "cache" / key
        path.mkdir(exist_ok=True)
        env[key] = str(P.home()) if key == "HOME" and p.get("direct") else str(path)
    for k, x in p["resources"].items():
        env[k] = x["path"]
    env.update(
        CUDA_VISIBLE_DEVICES=",".join(p["uuids"]),
        GPUJOB_NGPUS=str(len(p["cards"])),
        MASTER_PORT=str(port),
        MASTER_ADDR="127.0.0.1",
        GPUJOB_CARDS=",".join(map(str, p["cards"])),
        GPUJOB_ID=p["id"],
        GPUJOB_OUTPUT=str(output_dir(r, p, p["outputs"][0])),
        TMPDIR=str(r / "tmp"),
        TMP=str(r / "tmp"),
        TEMP=str(r / "tmp"),
    )
    if p.get("route"):
        argv = companion().routed(r, p, argv, env)
    if p.get("image"):
        argv = companion().docker_argv(r, p, env, argv)
    meta = r / "meta"
    with (r / "logs/run.log").open("ab", buffering=0) as log, (r / "logs/stdout.log").open(
        "ab"
    ) as out, (r / "logs/stderr.log").open("ab") as err:
        worker = sp.Popen(
            argv,
            cwd=str(safe(project_dir(r, p) / p.get("cwd", "."))),
            env=env,
            start_new_session=True,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        failures = []

        def pump(pipe, stream):
            try:
                with pipe:
                    while True:
                        buf = os.read(pipe.fileno(), 65536)
                        if not buf:
                            break
                        stream.write(buf)
                        stream.flush()
                        log.write(buf)
            except OSError as exc:
                failures.append(str(exc))

        threads = [
            threading.Thread(target=pump, args=pair)
            for pair in ((worker.stdout, out), (worker.stderr, err))
        ]
        for thread in threads:
            thread.start()
        started = birth(worker.pid)
        reason = None
        sent = 0
        last = 0
        conflicts = 0
        while True:
            rc = worker.poll()
            if rc is not None:
                try:
                    while os.waitpid(-1, os.WNOHANG)[0] > 0:
                        pass
                except ChildProcessError:
                    break
            now = time.time()
            if not reason and (meta / "cancel").exists() and read(meta / "cancel") == proof:
                reason = "cancelled"
            if not reason and p["timeout"] and now - proof["time"] > p["timeout"]:
                reason = "timeout"
            if reason and p.get("image") and rc is None:
                companion().container(p["id"], "stop")
            if not reason and p["cards"] and now - last >= 8:
                last = now
                try:
                    devices = observe()
                    own = descendants(os.getpid())
                    if p.get("image"):
                        own.update(companion().container(p["id"], "pids"))
                    conflict = False
                    for i, u in zip(p["cards"], p["uuids"]):
                        v = devices[i]
                        if v["uuid"] != u or v["state"] in ("health", "restricted"):
                            reason = "device_changed"
                        if set(v["pids"]) - own:
                            conflict = True
                    conflicts = conflicts + 1 if conflict else 0
                    if conflicts >= 2:
                        reason = "external_gpu_process"
                except Exception:
                    reason = "telemetry_lost"
            if reason and (not sent or now - sent > 8):
                # Reparented loader processes can outlive the main process.
                children = {pid: birth(pid) for pid in descendants(os.getpid())}
                for pid, marker in children.items():
                    if marker and birth(pid) == marker:
                        try:
                            os.kill(pid, signal.SIGKILL if sent else signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                sent = now
            write(meta / "heartbeat", dict(time=now, pid=worker.pid, birth=started, reason=reason))
            time.sleep(1)
        if p.get("image"):
            companion().container(p["id"], "wait")
        for thread in threads:
            thread.join()
        if failures:
            write(meta / "error", failures[0])
        return reason or ("success" if rc == 0 and not failures else "failed"), rc


def owner(c, j, token):
    need(re.fullmatch(ID, j) and re.fullmatch(ID, token), "bad job identity", "IDENTITY")
    return dict(id=j, binding=digest([c["marker"], j, token]), uid=c["uid"], host=c["host"])


def workspace(c, j, token, create=False):
    w = guard(c)
    tag = owner(c, j, token)
    r = safe(w / "jobs" / j)
    if create and not r.exists():
        r.mkdir()
        for k in ("meta", "logs", "files", "tmp", "cache"):
            (r / k).mkdir()
        write(r / "meta/owner", tag)
    if r.exists():
        need(
            r.stat().st_uid == os.getuid() and read(safe(r / "meta/owner")) == tag,
            "job ownership mismatch",
            "IDENTITY",
        )
    return w, r


def supervise(c, j):
    w = guard(c)
    r = safe(w / "jobs" / rel(j))
    m = r / "meta"
    with lock(m / "lock", True):
        supervise_locked(w, r, m, j)


def supervise_locked(w, r, m, j):
    if (m / "start").exists() or (m / "final").exists() or not (m / "launch").exists():
        return
    try:
        plan = read(m / "plan")
        need(digest(plan) == read(m / "launch") and plan["id"] == j, "plan mismatch")
        if plan.get("direct"):
            check_mount(safe(plan["direct"]), plan["source_mount"])
            for path, s in plan["direct_sources"].items():
                need(signature(P(path)) == s, "queued local source changed: " + path, "CHANGED")
        else:
            verify(r / "files", plan["files"])
        if plan.get("environment"):
            companion().prelaunch(w, plan)
        for x in plan["resources"].values():
            verify_resource(w, x, plan["strict"])
        for x in plan.get("route", {}).get("verified", {}).values():
            verify_resource(w, x, True, False)
        capacity(w, plan["peak"], plan["reserve"])
        guards = []
        for u in sorted(plan["uuids"]):
            need(re.fullmatch("GPU-[a-zA-Z0-9-]+", u), "invalid device ID")
            guards.append(lock(w / "locks" / u))
        if plan["cards"]:
            for _ in range(2):
                devices = observe()
                for i, u in zip(plan["cards"], plan["uuids"]):
                    need(devices[i]["uuid"] == u, "device identity changed", "GPU")
                    need(devices[i]["state"] == "idle", "device in use", "BUSY")
                time.sleep(0.25)
        port, portlock = master_port(w)
        for name in plan["outputs"]:
            output_dir(r, plan, name).mkdir(parents=True, exist_ok=True)
        if plan.get("direct"):
            write(m / "before", {k: signature(path) for k, path in local_files(r, plan)})
        proof = dict(
            id=j,
            binding=read(m / "owner")["binding"],
            time=time.time(),
            pid=os.getpid(),
            birth=birth(os.getpid()),
            boot=BOOT,
            port=port,
            uuids=plan["uuids"],
            cards=plan["cards"],
        )
        proof["command"] = command(plan, r, port)[0]
        write(m / "start", proof)
    except Exception as e:
        write(m / "blocked", dict(reason=str(e), code=getattr(e, "code", "PREFLIGHT")))
        (m / "launch").unlink()
        return
    try:
        state, rc = monitor(w, r, plan, proof, port)
    except Exception as e:
        if descendants(os.getpid()):
            raise
        write(m / "error", str(e))
        state, rc = "failed", 126
    final = dict(start=proof, ended=time.time(), state=state, exit_code=rc)
    if (m / "error").is_file():
        final["tool_error"] = read(m / "error")
    write(m / "final", final)


def declared(k, paths):
    return any(k == p or k.startswith(p + "/") for p in paths)


def marker_record(path, cap=None):
    need(safe(path).is_file() and path.stat().st_size <= 2**20, "bad publish marker")
    sig = stamp(path)
    doc = read(path)
    if cap is not None:
        need(
            isinstance(doc, dict)
            and set(doc) == {"step", "files"}
            and type(doc["step"]) is int
            and doc["step"] >= 0,
            "bad checkpoint step",
        )
        parts = doc["files"]
    else:
        parts = doc
    need(isinstance(parts, dict) and 0 < len(parts) <= 4096, "bad publication list")
    for part, v in parts.items():
        need(
            rel(part) != path.name
            and ".partial" not in P(part).parts
            and isinstance(v, list)
            and len(v) == 2
            and type(v[0]) is int
            and v[0] >= 0
            and isinstance(v[1], str)
            and re.fullmatch("[a-f0-9]{64}", v[1]),
            "invalid publication entry",
        )
    need(cap is None or sum(x[0] for x in parts.values()) <= cap, "stream exceeds cap", "BUDGET")
    need(stamp(path) == sig, "changed publication", "CHECKSUM")
    return sig, doc, parts


def publications(r, p):
    out = output_dir(r, p, p["outputs"][0])
    items = []
    for k in p.get("publish", []):
        f = safe(out / rel(k))
        if f.exists():
            sig, doc, parts = marker_record(f)
            for part, v in parts.items():
                need(
                    part != k and safe(out / part).stat().st_size == v[0], "incomplete publication"
                )
            items.append(dict(key=k, files=dict(parts, **{k: sig}), sha=sig[1]))
    for key, cap in p.get("checkpoint_streams", {}).items():
        base = safe(out / "gpujob-stream" / rel(key))
        f = safe(base / "publish.json")
        if not f.exists():
            continue
        ack = safe(out / "gpujob-acks" / key / (stamp(f)[1] + ".json"))
        if ack.exists():
            continue
        sig, doc, parts = marker_record(f, cap)
        for part, v in parts.items():
            need(safe(base / part).stat().st_size == v[0], "incomplete checkpoint")
        items.append(
            dict(key=key, step=doc["step"], sha=sig[1], files=dict(parts, **{"publish.json": sig}))
        )
    return items


def acknowledge(r, p, q):
    key, sha = q["key"], q["sha"]
    need(key in p["checkpoint_streams"] and re.fullmatch("[a-f0-9]{64}", sha), "unknown checkpoint")
    out = output_dir(r, p, p["outputs"][0])
    marker = out / "gpujob-stream" / rel(key) / "publish.json"
    dst = safe(out / "gpujob-acks" / key / (sha + ".json"))
    sig, doc, parts = marker_record(marker, p["checkpoint_streams"][key])
    need(sig[1] == sha and q["step"] == doc["step"], "stale checkpoint", "CHECKSUM")
    verify(marker.parent, parts)
    need(stamp(marker) == sig, "marker changed", "CHECKSUM")
    dst.parent.mkdir(parents=True, exist_ok=True)
    ack = dict(job=q["id"], step=doc["step"], stream=key, sha256=sha)
    write(dst, ack)
    return ack


def inventory(r, p, extra, accept_empty):
    # Identify new or changed work files. Never enumerate external data roots.
    need(
        all(x.name in {"files", "meta", "logs", "tmp", "cache"} for x in r.iterdir()),
        "new files outside project tree; export with rescue",
        "EXTRA_ROOT",
    )
    need(
        all(
            x.name
            in {
                "before",
                "owner",
                "launch",
                "blocked",
                "plan",
                "start",
                "final",
                "error",
                "heartbeat",
                "cancel",
                "lock",
            }
            for x in (r / "meta").iterdir()
        ),
        "unexpected metadata; inspect workspace",
        "EXTRA_ROOT",
    )
    names = list(map(rel, p["outputs"]))
    more = list(map(rel, extra))
    found = {}
    unknown = []
    counts = dict.fromkeys(names, 0)
    before = read(r / "meta/before") if p.get("direct") and (r / "meta/before").exists() else {}
    listing = (
        local_files(r, p)
        if p.get("direct")
        else ((rel(str(f.relative_to(r / "files"))), f) for f in walk(r / "files"))
    )
    for k, f in listing:
        if p.get("direct") and (not (r / "meta/start").is_file() or before.get(k) == signature(f)):
            continue
        v = stamp(f)
        if k in p["files"] and v == p["files"][k]:
            continue
        if declared(k, names + more):
            found["files/" + k] = v
            for d in names:
                if declared(k, [d]) and v[0] > 0:
                    counts[d] += 1
        else:
            unknown.append(k)
    for k in more:
        need(any(declared(f[6:], [k]) for f in found), "no new files at " + k, "MISSING")
    for f in walk(r / "logs"):
        found[str(f.relative_to(r))] = stamp(f)
    for k in ("start", "final", "heartbeat", "error"):
        if (r / "meta" / k).exists():
            found["meta/" + k] = stamp(r / "meta" / k)
    # A socket in private scratch is disposable only after the supervisor is gone.
    for d in ("cache", "tmp"):
        for base, dirs, files in os.walk(
            str(safe(r / d)), onerror=lambda e: (_ for _ in ()).throw(e)
        ):
            for n in files + dirs:
                path = P(base) / n
                st = path.lstat()
                if stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid():
                    continue
                if not (
                    stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)
                ) or path.suffix.lower() in (
                    ".pt",
                    ".pth",
                    ".ckpt",
                    ".safetensors",
                    ".onnx",
                    ".bin",
                    ".npz",
                    ".pkl",
                    ".csv",
                    ".jsonl",
                ):
                    unknown.append(str(path.relative_to(r)) + " [scratch]")
    for marker in p.get("publish", []):
        output = output_dir(r, p, names[0])
        f = safe(output / rel(marker))
        if f.exists():
            verify(output, marker_record(f)[2])
    missing = [k for k, n in counts.items() if not n]
    for k in p.get("required", []):
        need(
            "files/" + k in found and found["files/" + k][0] > 0,
            "required artifact missing: " + k,
            "MISSING_OUTPUT",
        )
    for name in found:
        if name.startswith("files/") and name.endswith(".index.json"):
            index = r / name
            if p.get("direct"):
                key = next(k for k in names if declared(name[6:], [k]))
                index = output_dir(r, p, key) / P(name[6:]).relative_to(key)
            for shard in read(index).get("weight_map", {}).values():
                key = str((P(name).parent / rel(shard)))
                need(key in found and found[key][0] > 0, "missing shard " + key, "CHECKSUM")
    need(not unknown, "undeclared work files: " + ", ".join(unknown[:6]), "EXTRA")
    need(not missing or accept_empty, "empty output: " + ", ".join(missing), "EMPTY")
    return found


def no_mounts(r):
    for line in P("/proc/self/mountinfo").read_text().splitlines():
        loc = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        need(loc != str(r) and not loc.startswith(str(r) + "/"), "nested mount", "MOUNT")


def cache_stage(w, r, q):
    needed = []
    payload = 0
    eligible = set(q["cacheable"])
    for k, v in q["files"].items():
        dst = safe(r / "files" / rel(k))
        if dst.exists() and stamp(dst) == v:
            continue
        need(re.fullmatch("[a-f0-9]{64}", v[1]), "invalid digest")
        blob = safe(w / "cache" / v[1])
        if k in eligible and blob.is_file() and stamp(blob) == v:
            copy(blob, dst)
        else:
            needed.append(k)
            payload += v[0]
    return dict(needed=needed, bytes=payload)


def state(r):
    m = r / "meta"
    if (m / "final").is_file():
        final = read(m / "final")
        return dict(state="finished", final=final)
    if (m / "start").is_file():
        proof = read(m / "start")
        need(living(proof), "lost supervisor; inspect retained workspace " + str(r), "INTERRUPTED")
        return dict(
            state="running",
            proof=proof,
            heartbeat=read(m / "heartbeat") if (m / "heartbeat").exists() else {},
        )
    if (m / "launch").is_file():
        need(
            time.time() - (m / "launch").stat().st_mtime < 900,
            "uncertain launch; retained " + str(r),
            "INTERRUPTED",
        )
        return dict(state="launching")
    if (m / "blocked").exists():
        b = read(m / "blocked")
        if b["code"] == "BUSY":
            return dict(state="waiting")
        raise Problem(b["code"], b["reason"])
    return dict(state="prepared")


def companion():
    if __name__ == "__main__":
        sys.modules["worker"] = sys.modules[__name__]
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import agentops

    return agentops


def dispatch(c, q):
    w = guard(c)
    op = q["op"]
    if "volume" in q:
        need(q["volume"] == digest(c), "worker volume identity mismatch", "IDENTITY")
    if op == "inventory" or op.startswith(("map_", "env_")):
        return companion().dispatch(w, q)
    if op == "probe":
        env = q.get("python", "python3")
        py = shutil.which(env)
        need(py and os.access(py, os.X_OK), "missing executable " + env, "ENV")
        modules = q.get("requires", [])
        if modules:
            need(
                isinstance(modules, list)
                and all(re.fullmatch(r"[a-zA-Z_]\w*", mod) for mod in modules),
                "requires expects top-level modules",
            )
            check = sp.run(
                [
                    py,
                    "-I",
                    "-B",
                    "-c",
                    'import importlib.util as u,sys; print(",".join(s for s in sys.argv[1:] if u.find_spec(s) is None))',
                    *modules,
                ],
                stdin=sp.DEVNULL,
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                timeout=10,
            )
            need(
                not check.returncode and not check.stdout.strip(),
                "check interpreter and modules: " + check.stdout.decode(errors="replace").strip(),
                "ENV",
            )
        if q.get("gpu"):
            need(
                not any(shutil.which(a) for a in ("srun", "qsub", "bsub", "sbatch", "flux")),
                "site scheduler detected, request site allocation",
                "SITE",
            )
        driver = None
        if q.get("gpu") and shutil.which("nvidia-smi"):
            try:
                driver = smi("--query-gpu=driver_version")[0][0]
            except (OSError, sp.TimeoutExpired, Problem, IndexError):
                pass
        return dict(
            driver_version=driver,
            cached=companion().dispatch(w, dict(op="map_cache", files=q["code"]))["hits"]
            if q.get("code")
            else [],
            host=c["host"],
            arch=platform.machine(),
            work=str(w),
            free=shutil.disk_usage(str(w)).free,
            inodes=os.statvfs(str(w)).f_favail,
            python=py,
            rsync=bool(shutil.which("rsync")),
            devices=snapshot() if q.get("gpu") else [],
            time=time.time(),
        )
    if op == "resource_probe":
        x = q["resource"]
        root = safe(x["path"])
        check_mount(root, x["mount"])
        need(root.is_dir(), "resource volume missing " + str(root), "RESOURCE")
        return dict(path=str(root), mount=mount(root))
    if op == "resource":
        root = safe(P(q["path"]).expanduser())
        need(
            root.is_dir()
            and root != w
            and root not in w.parents
            and w not in root.parents
            and root != P.home(),
            "invalid resource root",
        )
        return dict(path=str(root), mount=mount(root))
    if op == "validate":
        return dict(path=verify_resource(w, q["resource"], q["strict"], q.get("save", True)))
    if op in ("incoming", "commit"):
        x = q["resource"]
        name = digest(x["files"])
        dest = safe(w / "resources" / name)
        tmp = safe(w / "resources" / (".pending-" + name))
        if not dest.exists():
            if op == "incoming":
                capacity(w, sum(v[0] for v in x["files"].values()), q["reserve"])
                tmp.mkdir(exist_ok=True)
                return dict(upload=str(tmp))
            verify(tmp, x["files"])
            need(tree(tmp) == x["files"], "unexpected resource files")
            with lock(w / "locks" / ("resource-" + name)):
                need(not dest.exists(), "version exists")
                os.rename(str(tmp), str(dest))
                flushdir(dest.parent)
        verify(dest, x["files"])
        return dict(path=str(dest), mount=mount(dest))
    j = q["id"]
    w, r = workspace(c, j, q["token"], op == "prepare")
    if not r.exists():
        return dict(state="absent")
    m = r / "meta"
    if op == "state":
        status = state(r)
        if status["state"] == "running" and q.get("live"):
            plan = read(m / "plan")
            need(digest(plan) == q["live"], "plan mismatch")
            status["publications"] = publications(r, plan)
        return status
    if op == "ack":
        plan = read(m / "plan")
        need(state(r)["state"] == "running" and digest(plan) == q["live"], "stream not active")
        return acknowledge(r, plan, q)
    if op == "salvage":
        with lock(m / "lock"):
            proof = read(m / "start") if (m / "start").exists() else None
            need(not proof or not living(proof), "supervisor is still running")
            no_mounts(r)
            result = {}
            for name in q["paths"]:
                rel(name)
                need(name.split("/")[0] != "meta", "do not export private metadata")
                for f in walk(r / name):
                    result[str(f.relative_to(r))] = stamp(f)
            return dict(files=result)
    if op == "cancel":
        if (
            (m / "blocked").is_file()
            and not (m / "launch").exists()
            and not (m / "start").exists()
            and not (m / "final").exists()
        ):
            with lock(m / "lock"):
                need(
                    not any((m / k).exists() for k in ("start", "launch", "final")), "launch raced"
                )
                write(
                    m / "final",
                    dict(start=None, ended=time.time(), state="cancelled", exit_code=None),
                )
        st = state(r)
        if st["state"] == "running":
            a = st["proof"]
            need(a["binding"] == read(m / "owner")["binding"] and living(a), "stale PID")
            write(m / "cancel", a)
        elif st["state"] in ("waiting", "prepared"):
            with lock(m / "lock"):
                need(state(r)["state"] in ("waiting", "prepared"), "launch raced")
                write(
                    m / "final",
                    dict(
                        start=None,
                        ended=time.time(),
                        state="failed" if q.get("busy_fail") else "cancelled",
                        exit_code=None,
                    ),
                )
        return state(r)
    with lock(m / "lock"):
        st = state(r)
        if op == "prepare":
            need(st["state"] == "prepared", "already dispatched", "CONFLICT")
            capacity(w, q["bytes"], q["reserve"])
            return cache_stage(w, r, q)
        if op == "start":
            if st["state"] not in ("waiting", "prepared"):
                return st
            p = q["plan"]
            need(
                p["id"] == j and len(p["cards"]) == len(set(p["cards"])) == len(p["uuids"]),
                "bad plan",
            )
            if (m / "plan").exists():
                old = read(m / "plan")
                need(
                    dict(old, cards=p["cards"], uuids=p["uuids"]) == p,
                    "only unstarted card assignment can change",
                    "CONFLICT",
                )
            for k in [] if p.get("direct") else p["executable"]:
                (safe(r / "files" / rel(k))).chmod(0o700)
            for k in p["cacheable"]:
                f = safe(r / "files" / rel(k))
                v = p["files"][k]
                need(re.fullmatch("[a-f0-9]{64}", v[1]), "invalid blob")
                blob = safe(w / "cache" / v[1])
                if (
                    not blob.exists()
                    and stamp(f) == v
                    and shutil.disk_usage(str(w)).free > p["reserve"] + p["peak"] + v[0]
                ):
                    copy(f, blob)
            write(m / "plan", p)
            write(m / "launch", digest(p))
            with (r / "logs/worker.log").open("ab") as log:
                sp.Popen(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        str(HERE / "worker.py"),
                        "watch",
                        j,
                        str(c.get("config", HERE / "node.json")),
                    ],
                    stdin=sp.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                    close_fds=True,
                )
            return dict(state="launching")
        need(op in ("manifest", "clean") and st["state"] == "finished", "not finished")
        final = st["final"]
        if final["start"]:
            need(
                final["start"] == read(m / "start")
                and not living(final["start"])
                and final["start"]["binding"] == read(m / "owner")["binding"],
                "supervisor identity uncertain",
                "INTERRUPTED",
            )
        need(
            read(m / "plan") == q["plan"] if (m / "plan").exists() else not final["start"],
            "plan changed",
            "CONFLICT",
        )
        no_mounts(r)
        files = inventory(r, q["plan"], q["extra"], q["accept_empty"])
        receipt = digest([j, q["token"], files, final])
        if op == "clean":
            need(
                q["receipt"] == receipt and q["files"] == files,
                "invalid collection receipt",
                "CHECKSUM",
            )
            guard(c)
            no_mounts(r)
            need(
                shutil.rmtree.avoids_symlink_attacks and r.parent == w / "jobs" and r.name == j,
                "unsafe cleanup",
            )
            shutil.rmtree(str(r))
            need(not os.path.lexists(str(r)), "cleanup incomplete", "CLEANUP")
            return dict(state="absent")
        return dict(files=files, receipt=receipt, final=final)


def rpc_main():
    c = read(
        P(sys.argv[3]) if len(sys.argv) == 4 and sys.argv[1] == "watch" else HERE / "node.json"
    )
    if len(sys.argv) > 1:
        if sys.argv[1] == "watch":
            supervise(c, sys.argv[2])
            return
        if sys.argv[1] == "rsync":
            guard(c)
            need(
                sys.argv[2] == digest(c) and sys.argv[3] == "--server",
                "rsync node mismatch",
                "IDENTITY",
            )
            os.execv("/usr/bin/rsync", ["rsync"] + sys.argv[3:])
        raise SystemExit(2)
    try:
        print(json.dumps(dispatch(c, json.load(sys.stdin))))
    except Exception as e:
        print(json.dumps(dict(error=getattr(e, "code", "WORKER"), message=str(e))))


if __name__ == "__main__":
    rpc_main()
