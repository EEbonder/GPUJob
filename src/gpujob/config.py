"""Installation-local TOML registry, node bootstrap and SSH transport."""
import base64
import json
import os
import re
import secrets
import stat
import shlex
import subprocess as sp
import time
import tomllib
from pathlib import Path as P
from worker import (
    HERE,
    Problem,
    digest,
    dispatch,
    encoded,
    flushdir,
    guard,
    initialize,
    lock,
    need,
    read,
    rel,
    safe,
    tree,
    write,
)

PROGRAM = os.environ.get("GPUJOB_PROGRAM", "gpujob")
CFG = P(os.environ.get("GPUJOB_CONFIG", P.home() / ".config" / PROGRAM)).absolute()
BIN = P(os.environ.get("GPUJOB_BIN", P.home() / ".local/bin" / PROGRAM))
VERSION = "5.4.0rc1"
ROOT = P(os.environ["GPUJOB_ROOT"]) if "GPUJOB_ROOT" in os.environ else None
DEFAULT_WORK = ROOT / "runtime" if ROOT else P.home() / (PROGRAM + "-work")
LOG = ROOT / "logs/service.log" if ROOT else CFG / "service.log"


def name(k):
    need(
        isinstance(k, str) and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", k),
        "invalid name: " + str(k),
    )
    return k


def literal(x):
    if isinstance(x, dict):
        return "{ " + ", ".join(literal(k) + " = " + literal(v) for k, v in x.items()) + " }"
    if isinstance(x, list):
        return "[" + ", ".join(map(literal, x)) + "]"
    return json.dumps(x, ensure_ascii=False, allow_nan=False)


def toml(p):
    try:
        with safe(p).open("rb") as f:
            return tomllib.load(f)
    except (tomllib.TOMLDecodeError, UnicodeError) as exc:
        raise Problem("CONFIG_INVALID", "invalid TOML: " + str(p)) from exc


def save_toml(p, data, update=False):
    need(update or not p.exists(), "already configured: " + str(p), "CONFLICT")
    p.parent.mkdir(exist_ok=True, parents=True)

    def key(k):
        return k if re.fullmatch("[A-Za-z0-9_-]+", k) else literal(k)

    def table(obj, prefix=""):
        text = "".join(
            key(k) + " = " + literal(v) + "\n" for k, v in obj.items() if not isinstance(v, dict)
        )
        for k, v in obj.items():
            if isinstance(v, dict):
                section = prefix + key(k)
                text += "\n[" + section + "]\n" + table(v, section + ".")
        return text

    s = "# GPUJob · per-user settings\n" + table(data)
    need(tomllib.loads(s) == data, "TOML roundtrip")
    tmp = p.parent / (".draft-" + secrets.token_hex(8))
    safe(p)
    mode = stat.S_IMODE(p.stat().st_mode) if p.exists() else 0o600
    try:
        with tmp.open("x", encoding="utf8") as f:
            os.fchmod(f.fileno(), mode)
            f.write(s)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        flushdir(p.parent)
    finally:
        tmp.unlink(missing_ok=True)


def settings():
    need((CFG / "settings.toml").is_file(), "run " + PROGRAM + " init first", "CONFIG")
    return toml(CFG / "settings.toml")


def nodes():
    ns = {p.stem: toml(p) for p in (CFG / "nodes").glob("*.toml")}
    need(settings()["local"] in ns, "no local node", "CONFIG")
    return ns


def node_key(key):
    if key in (None, "auto"):
        return key
    ns = nodes()
    if key in ns:
        return key
    matches = [k for k in ns if k.casefold() == key.casefold()]
    need(len(matches) == 1, "unknown or ambiguous node " + str(key) + "; check servers", "NODE")
    return matches[0]


def local():
    return nodes()[settings()["local"]]


def work():
    return guard(local()["volume"])


def addr(n):
    return ".local/share/gpujob-nodes/" + n["volume"]["cluster"] + "/worker.py"


def ssh(n):
    args = ["/usr/bin/ssh"]
    if n.get("ssh_config"):
        args += ["-F", n["ssh_config"]]
    return args + [
        "-T",
        "-oBatchMode=yes",
        "-oClearAllForwardings=yes",
        "-oPermitLocalCommand=no",
        "-oForwardAgent=no",
        "-oStrictHostKeyChecking=yes",
        "-oUpdateHostKeys=no",
        "-oConnectTimeout=7",
        "-oServerAliveInterval=12",
        "-oServerAliveCountMax=3",
    ]


def transport(argv, data, timeout):
    try:
        r = sp.run(argv, input=data, stdout=sp.PIPE, stderr=sp.PIPE, timeout=timeout)
    except sp.TimeoutExpired:
        raise Problem("LINK", "connection timeout")
    if r.returncode:
        raise Problem(
            "LINK",
            "SSH/worker rc=%s %s"
            % (
                r.returncode,
                r.stderr.decode(errors="replace").splitlines()[-1][:180]
                if r.stderr
                else "check SSH and interpreter",
            ),
        )
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise Problem("LINK", "worker returned invalid response")
    if out.get("error"):
        raise Problem(out["error"], out["message"])
    return out


def rpc(n, op, **data):
    q = dict(op=op, volume=digest(n["volume"]), **data)
    if not n["ssh"]:
        return dispatch(n["volume"], q)
    return transport(
        ssh(n) + [n["ssh"], "/usr/bin/python3", "-I", "-B", addr(n)],
        encoded(q),
        25
        if op
        in (
            "probe",
            "env_catalog",
            "env_root",
            "env_probe",
            "inventory",
            "map_root",
            "resource_probe",
        )
        else 60
        if op == "env_inspect"
        else 14400,
    )


def transfer(n, src, dst, keys, push):
    if not keys:
        return {}
    left, right = str(src) + "/", str(dst) + "/"
    argv = [
        "/usr/bin/rsync",
        "-r",
        "-s",
        "--from0",
        "--files-from=-",
        "--no-owner",
        "--no-group",
        "--no-perms",
        "--checksum",
        "--partial-dir=.partial",
        "--timeout=120",
        "--stats",
    ]
    if n["ssh"]:
        argv += [
            "-e",
            shlex.join(ssh(n)),
            "--rsync-path=/usr/bin/python3 -I -B " + addr(n) + " rsync " + digest(n["volume"]),
        ]
        if push:
            right = n["ssh"] + ":" + right
        else:
            left = n["ssh"] + ":" + left
    work()
    t = time.monotonic()
    r = sp.run(
        argv + [left, right],
        input=b"".join(rel(k).encode() + b"\0" for k in keys),
        stdout=sp.PIPE,
        stderr=sp.PIPE,
        env=dict(os.environ, LC_ALL="C"),
    )
    if r.returncode:
        raise Problem(
            "TRANSFER", "rsync rc=%d %s" % (r.returncode, r.stderr.decode(errors="replace")[:200])
        )
    stats = {
        k: int(v.replace(",", ""))
        for k, v in re.findall(
            r"^(Literal data|Matched data|Total bytes sent|Total bytes received): ([\d,]+)",
            r.stdout.decode(errors="replace"),
            re.M,
        )
    }
    return dict(seconds=round(time.monotonic() - t, 3), stats=stats)


def provision(alias, host, root, sshconf="", allow=False, update=False, identity=None):
    name(alias)
    need(re.fullmatch(r"(?:[a-zA-Z0-9_.]+@)?[a-zA-Z0-9][a-zA-Z0-9_.-]*", host), "use an SSH alias")
    cfg = settings()
    file = CFG / "nodes" / (alias + ".toml")
    need(update or not file.exists(), "node exists", "CONFLICT")
    expected = None
    if update:
        tmp = toml(file)
        expected = digest(tmp["volume"])
        need(tmp["ssh"] == host and tmp["ssh"], "remote node mismatch")
        sshconf = tmp["ssh_config"]
    tmp = dict(ssh=host, ssh_config=sshconf)
    cluster = cfg["cluster"] + "-" + alias
    files = {
        f: base64.b64encode((HERE / f).read_bytes()).decode()
        for f in ("worker.py", "agentops.py", "envscan.py")
    }
    # Reuse the same identity checks on a lost reply. The "check" operation
    # can only read a complete, matching installation and cannot initialize it.
    script = """import base64,sys,os,json
from pathlib import Path as P
os.umask(0o077)
files={f:base64.b64decode(data) for f,data in %r.items()}
home=P.home()/'.local/share/gpujob-nodes'/%r
ns=dict(__name__='bootstrap',__file__=str(home/'worker.py'))
exec(compile(files['worker.py'],'worker.py','exec'),ns)
try:
 ns['safe'](home)
 expected=%r
 check=sys.argv[1:] == ['check']
 if expected or check:
  v=ns['read'](ns['safe'](home/'node.json'))
  ns['guard'](v)
  if check:
   ns['need'](v['cluster']==home.name and P(v['work'])==P(%r).expanduser(),'unknown registration')
   ns['need'](all(ns['safe'](home/f).read_bytes()==b for f,b in files.items()),'worker differs')
  else:
   ns['need'](ns['digest'](v)==expected,'node registration mismatch')
 else:
  ns['need'](not home.exists(),'node already registered')
  v=ns['initialize'](%r,home.name,%r,%r)
  home.mkdir(parents=True)
  ns['write'](home/'node.json',v)
 if not check:
  for f in ('envscan.py','agentops.py','worker.py'):
   tmp=home/(f+'.new')
   ns['safe'](tmp).write_bytes(files[f])
   os.replace(str(tmp),str(home/f))
 print(json.dumps(dict(volume=v)))
except Exception as e:
 print(json.dumps(dict(error=getattr(e,'code','SETUP'),message=str(e))))
""" % (
        files,
        cluster,
        expected,
        root,
        root,
        allow,
        identity,
    )
    command = ssh(tmp) + [host, "/usr/bin/python3", "-I", "-B", "-"]
    try:
        v = transport(command, script.encode(), 45)["volume"]
    except Problem as exc:
        if update or exc.code != "LINK":
            raise
        try:
            v = transport(command + ["check"], script.encode(), 25)["volume"]
        except Problem:
            raise exc
    n = dict(tmp, volume=v, name=alias)
    if not update:
        with lock(CFG / "register.lock", True):
            need(
                settings()["cluster"] == cfg["cluster"]
                and all(v["volume"]["host"] != n["volume"]["host"] for v in nodes().values()),
                "node changed",
                "CONFLICT",
            )
            save_toml(file, n)
    return n


def init_root(alias, path, allow=False, identity=None):
    name(alias)
    safe(CFG)
    need(not (CFG / "settings.toml").exists(), "already initialized", "CONFLICT")
    key = secrets.token_hex(8)
    vol = initialize(path, key, allow, identity)
    vol["config"] = str(CFG / "volume.json")
    n = dict(name=alias, ssh="", volume=vol)
    save_toml(CFG / "nodes" / (alias + ".toml"), n)
    save_toml(CFG / "settings.toml", dict(local=alias, cluster=key, reserve_gib=8))
    write(CFG / "volume.json", vol)
    return n


def registry(kind):
    return {f.stem: toml(f) for f in (CFG / kind).glob("*.toml")}


def bind_env(alias, local_python, assignments):
    m = {settings()["local"]: local_python}
    for v in assignments:
        k, p = v.split("=", 1)
        m[name(k)] = p
    for k, p in m.items():
        need(k in nodes() and p.startswith("/"), "expected node=/absolute/python")
        rpc(nodes()[k], "probe", python=p)
    save_toml(CFG / "env" / (name(alias) + ".toml"), m)
    return m


def bind_resource(alias, src, assignments, manifest=None):
    cfg = CFG / "resources" / (name(alias) + ".toml")
    root = safe(P(src).absolute())
    need(
        root.is_dir()
        and root != P.home()
        and len(root.parts) >= 3
        and not (work() == root or work() in root.parents or root in work().parents),
        "select a dedicated dataset or model directory",
    )
    need(manifest or len(root.parts) >= 4, "broad root requires an explicit manifest")
    files = read(P(manifest)) if manifest else tree(root)
    need(files and isinstance(files, dict), "empty resource")
    for k, v in files.items():
        rel(k)
        need(
            isinstance(v, list) and len(v) == 2 and re.fullmatch("[a-f0-9]{64}", v[1]),
            "manifest expects path: [bytes, sha256]",
        )
    version = digest(files)
    locs = {settings()["local"]: str(root)}
    for item in assignments:
        k, p = item.split("=", 1)
        locs[name(k)] = p
    data = {}
    for k, p in locs.items():
        n = nodes()[k]
        loc = rpc(n, "resource", path=p)
        rpc(n, "validate", resource=dict(loc, files=files, version=version), strict=True)
        data[k] = loc
    directory = CFG / "manifests"
    directory.mkdir(exist_ok=True)
    write(directory / version, files)
    save_toml(cfg, dict(locations=data, version=version))
    return dict(
        name=alias, files=len(files), bytes=sum(v[0] for v in files.values()), version=version
    )


def resource(alias, node):
    if alias.startswith("map:"):
        key = name(alias[4:])
        loc = registry("maps").get(key, {}).get(node)
        need(loc, "no mapped root on " + node + ": " + key, "RESOURCE")
        return dict(loc, files={}, version=digest(loc))
    x = registry("resources")[name(alias.removeprefix("resource:"))]
    need(node in x["locations"], "missing resource " + alias + " on " + node, "RESOURCE")
    files = read(CFG / "manifests" / x["version"])
    need(digest(files) == x["version"], "manifest altered", "CHECKSUM")
    return dict(x["locations"][node], version=x["version"], files=files)


def push_resource(alias, target):
    with lock(CFG / ("resource-" + name(alias) + ".lock")):
        return upload_resource(alias, target)


def upload_resource(alias, target):
    n = nodes()[target]
    need(n["ssh"], "use a remote node")
    file = CFG / "resources" / (name(alias) + ".toml")
    x = toml(file)
    need(target not in x["locations"], "already mapped, register a new version", "CONFLICT")
    source = resource(alias, settings()["local"])
    rpc(local(), "validate", resource=source, strict=True)
    q = dict(resource=source, reserve=settings()["reserve_gib"] << 30)
    reply = rpc(n, "incoming", **q)
    stats = {}
    if "upload" in reply:
        stats = transfer(n, source["path"], reply["upload"], source["files"], True)
        reply = rpc(n, "commit", **q)
    x["locations"][target] = reply
    save_toml(file, x, True)
    return dict(version=x["version"], target=target, transfer=stats)
