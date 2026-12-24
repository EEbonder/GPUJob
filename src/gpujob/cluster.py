"""Explicit SSH alias discovery. Never expand Match exec or connect to a discovered host."""
from pathlib import Path as P
import glob, shlex, re, secrets
import config as c
from worker import need, Problem, safe, lock


def aliases(path=""):
    pending = [P(path or "~/.ssh/config").expanduser().absolute()]
    seen = set()
    names = set()
    while pending:
        file = pending.pop()
        if file in seen or not file.is_file():
            continue
        seen.add(file)
        need(len(seen) <= 128, "SSH include limit")
        for raw in file.read_text(errors="replace").splitlines():
            line = re.sub(r"^(\s*\w+)\s*=\s*", r"\1 ", raw)
            parts = shlex.split(line, comments=True)
            if not parts:
                continue
            if parts[0].lower() == "include":
                for x in parts[1:]:
                    pat = P(x).expanduser()
                    if not pat.is_absolute():
                        pat = P.home() / ".ssh" / pat
                    pending.extend(P(y) for y in glob.glob(str(pat)))
            if parts[0].lower() == "host":
                names.update(k for k in parts[1:] if re.fullmatch(r"[A-Za-z0-9][\w.-]*", k))
    return sorted(names)


def discover(a):
    ns = c.nodes() if (c.CFG / "settings.toml").exists() else {}
    hosts = aliases(a.ssh_config)
    rows = []
    for host in sorted(set(hosts) | {n["ssh"] for n in ns.values() if n["ssh"]}):
        reg = [k for k, n in ns.items() if n["ssh"] == host]
        row = dict(
            ssh=host,
            configured=host in hosts,
            registered=reg,
            state="registered" if reg else "configured",
        )
        if a.check == host:
            try:
                if reg:
                    c.rpc(ns[reg[0]], "probe")
                else:
                    probe(host, a.ssh_config)
                row["state"] = "verified"
            except Problem as e:
                row.update(state="unreachable", reason=str(e))
        rows.append(row)
    if a.check:
        need(any(a.check == v["ssh"] for v in rows), "unknown SSH alias")
    return dict(hosts=rows, next=c.PROGRAM + " add SSH_ALIAS")


def probe(host, conf):
    need(re.fullmatch(r"(?:[\w.]+@)?[a-zA-Z0-9][\w.-]*", host), "use an SSH alias")
    nonce = secrets.token_hex(32)
    script = (
        """import sys,tempfile,json,hashlib,os,shutil,platform,socket,pwd
from pathlib import Path
x=bytes.fromhex(%r)
with tempfile.TemporaryFile() as f:
 f.write(x);f.seek(0);b=f.read()
print(json.dumps(dict(sha=hashlib.sha256(b).hexdigest(),echo=b.hex(),account=pwd.getpwuid(os.getuid()).pw_name,home=str(Path.home()),user=os.getuid(),host=socket.gethostname(),system=platform.system(),python=sys.version_info[:2],rsync=Path('/usr/bin/rsync').is_file(),findmnt=bool(shutil.which('findmnt')))))
"""
        % nonce
    )
    x = c.transport(
        c.ssh(dict(ssh_config=conf)) + [host, "/usr/bin/python3", "-I", "-B", "-"],
        script.encode(),
        25,
    )
    import hashlib

    need(
        x["echo"] == nonce and x["sha"] == hashlib.sha256(bytes.fromhex(nonce)).hexdigest(),
        "SSH round trip",
        "CHECKSUM",
    )
    need(
        x["system"] == "Linux" and x["python"] >= [3, 7] and x["rsync"] and x["findmnt"],
        "need Linux, /usr/bin/python3 >=3.7, /usr/bin/rsync and findmnt",
        "ENV",
    )
    return x


def workspace(host=None, conf="", path=None, allow=False):
    """Read-only bootstrap probe, also usable before a worker exists."""
    if not host:
        from worker import work_options

        return work_options(c.PROGRAM, path, str(c.DEFAULT_WORK), allow)
    checked = probe(host, conf)
    request = (c.PROGRAM, path, None, allow)
    source = (c.HERE / "worker.py").read_text()
    script = """import json
ns=dict(__name__="inspect", __file__="worker.py")
exec(compile(%r,"worker.py","exec"),ns)
try:
 print(json.dumps(ns["work_options"](*%r)))
except Exception as e:
 print(json.dumps(dict(error=getattr(e,'code','PATH'),message=str(e))))
""" % (
        source,
        request,
    )
    report = c.transport(
        c.ssh(dict(ssh_config=conf)) + [host, "/usr/bin/python3", "-I", "-B", "-"],
        script.encode(),
        25,
    )
    need(
        report["host"] == checked["host"] and report["account"] == checked["account"],
        "SSH destination changed",
        "IDENTITY",
    )
    return dict(report, checked=checked)


def initialized():
    return (c.CFG / "settings.toml").is_file()


def start_local(alias, path, allow=False, identity=None):
    from scheduler import schema

    safe(c.CFG).mkdir(exist_ok=True, parents=True)
    with lock(c.CFG / "register.lock", True):
        if initialized():
            n = c.local()
            c.work()
            need(
                str(P(path).expanduser()) == n["volume"]["work"],
                "registered work root is fixed; use the migration guide",
                "CONFLICT",
            )
        else:
            n = c.init_root(alias, path, allow, identity)
        schema()
    return dict(node=n["name"], work=n["volume"]["work"])


def init(a, interactive):
    if a.probe:
        return workspace(a.ssh, a.ssh_config, a.work, a.allow_root_fs)
    need(not a.ssh, "use init --probe --ssh HOST or add HOST", "USAGE")
    if a.work:
        return start_local(a.name, a.work, a.allow_root_fs, a.identity)
    if interactive:
        from onboarding import teach

        return teach(a)
    ready = initialized()
    return dict(
        initialized=ready,
        nodes={k: n["volume"]["work"] for k, n in c.nodes().items()} if ready else {},
        next=c.PROGRAM + (" config --json" if ready else " init --probe --json"),
    )


def add(a, expected=None):
    from scheduler import schema

    alias = c.name(a.name)
    need(alias != "auto", "reserved name auto")
    if (c.CFG / "settings.toml").exists() and any(
        k.casefold() == alias.casefold() for k in c.nodes()
    ):
        alias = c.node_key(alias)
    prior = c.nodes().get(alias, {}) if (c.CFG / "settings.toml").exists() else {}
    host = a.ssh or prior.get("ssh") or alias
    conf = (
        str(safe(P(a.ssh_config).expanduser().absolute()))
        if a.ssh_config
        else prior.get("ssh_config", "")
    )
    checked = probe(host, conf)
    need(
        expected is None or all(checked[k] == expected[k] for k in ("user", "host", "home")),
        "SSH target changed",
        "IDENTITY",
    )
    c.CFG.mkdir(exist_ok=True, parents=True)
    with lock(c.CFG / "register.lock", True):
        if not (c.CFG / "settings.toml").exists():
            c.init_root(a.local_name, a.local_work or str(c.DEFAULT_WORK), a.allow_root_fs)
        schema()
        ns = c.nodes()
        if alias in ns:
            n = ns[alias]
            need(
                n["ssh"] == host
                and (not conf or n["ssh_config"] == conf)
                and (
                    not a.work
                    or n["volume"]["work"] == a.work.replace("~/", checked["home"] + "/", 1)
                ),
                "alias already bound to different settings",
                "CONFLICT",
            )
            reused = True
        else:
            need(
                all(checked["host"] != v["volume"]["host"] for v in ns.values()),
                "server already registered under another alias",
                "CONFLICT",
            )
            retired = c.CFG / "removed" / ("node-" + alias + ".toml")
            if retired.exists():
                n = c.toml(retired)
                need(
                    host == n["ssh"] and (not a.work or a.work == n["volume"]["work"]),
                    "restore original node or choose another name",
                    "CONFLICT",
                )
                reused = True
            else:
                reused = False
    # Probe a retired node or initialize a new worker outside the registry lock.
    if not reused:
        n = c.provision(
            alias,
            host,
            a.work or "~/" + c.PROGRAM + "-work",
            conf,
            a.allow_root_fs,
            identity=getattr(a, "identity", None),
        )
    x = c.rpc(n, "inventory")
    need(
        x["hostname"] == checked["host"] and x["uid"] == checked["user"],
        "changed SSH destination",
        "IDENTITY",
    )
    with lock(c.CFG / "register.lock", True):
        if alias not in ns and reused:
            dest = c.CFG / "nodes" / (alias + ".toml")
            need(
                not dest.exists() and retired.exists() and c.toml(retired) == n,
                "node changed",
                "CONFLICT",
            )
            retired.rename(dest)
        need(c.nodes().get(alias) == n, "node changed", "CONFLICT")
    return dict(
        name=alias,
        reused=reused,
        work=n["volume"]["work"],
        ssh_roundtrip=True,
        inventory=x,
        next=c.PROGRAM + " run hello.py --on " + alias + ":cpu --wait",
    )


def active(node):
    from scheduler import rows, DONE

    return [r["id"] for r in rows() if r["state"] not in DONE and r["node"] in (node, None)]


def remove(alias, expected=None):
    alias = c.name(alias)
    need(alias in c.nodes() and c.nodes()[alias]["ssh"], "choose a registered remote")
    with lock(c.CFG / "register.lock", True):
        need(expected is None or c.nodes().get(alias) == expected, "node changed", "CONFLICT")
        need(not active(alias), "active or unverified jobs; inspect jobs --all", "BUSY")
        p = c.CFG / "nodes" / (alias + ".toml")
        out = c.CFG / "removed" / ("node-" + alias + ".toml")
        out.parent.mkdir(exist_ok=True)
        need(not out.exists(), "retired record already exists", "CONFLICT")
        p.rename(out)
    return dict(unregistered=alias, data_retained=True)
