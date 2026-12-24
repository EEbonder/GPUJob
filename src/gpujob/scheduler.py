"""One SQLite writer at a time, no network I/O in a transaction."""
import concurrent.futures
import mappings, itertools, environments
import contextlib
import hashlib
import delivery
import fcntl
import json
import os
import preferences
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess as sp
import time
from pathlib import Path as P
from worker import (
    BOOT,
    ID,
    Problem,
    birth,
    capacity,
    command,
    copy,
    digest,
    flushdir,
    output_dir,
    encoded,
    marker_record,
    guard,
    lock,
    need,
    no_mounts,
    read,
    rel,
    safe,
    signature,
    stamp,
    tree,
    verify,
    write,
)
from config import BIN, LOG, PROGRAM, local, nodes, rpc, settings, transfer, work
from project import build, candidate

DONE = {
    "success",
    "cancelled",
    "failed",
    "timeout",
    "device_changed",
    "telemetry_lost",
    "external_gpu_process",
}
STOP = DONE | {"held", "interrupted"}


@contextlib.contextmanager
def db():
    dbfile = work() / "queue.db"
    con = sqlite3.connect(str(dbfile), timeout=15)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def schema():
    with db() as c:
        c.executescript(
            """
        CREATE TABLE IF NOT EXISTS jobs(
         id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT UNIQUE, request TEXT UNIQUE,
         fingerprint TEXT, project TEXT, origin TEXT, target TEXT, node TEXT, state TEXT,
         cards TEXT DEFAULT '[]', note TEXT DEFAULT '', code TEXT DEFAULT '', created REAL,
         updated REAL, due REAL DEFAULT 0, retries INTEGER DEFAULT 0, cancel INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS events(id INTEGER, at REAL, state TEXT, code TEXT, note TEXT);
        """
        )


def rows(clause="1", args=()):
    with db() as c:
        return [
            dict(r) for r in c.execute("SELECT * FROM jobs WHERE " + clause + " ORDER BY id", args)
        ]


def job(i):
    r = rows("id=?", (int(i),))
    need(r, "unknown job #" + str(i), "JOB")
    return r[0]


def directory(a):
    need(re.fullmatch(ID, a["uuid"]), "invalid ID")
    return safe(work() / "submissions" / a["uuid"])


def archive(a):
    return safe(work() / "receipts" / ("%s-%s" % (a["id"], a["uuid"])))


def change(i, state, note="", code="", delay=0, **kw):
    now = time.time()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        old = c.execute("SELECT state,note,code FROM jobs WHERE id=?", (i,)).fetchone()
        if tuple(old) != (state, note, code):
            c.execute("INSERT INTO events VALUES (?,?,?,?,?)", (i, now, state, code, note))
        fields = dict(state=state, updated=now, note=note, code=code, due=now + delay, **kw)
        c.execute(
            "UPDATE jobs SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
            [*fields.values(), i],
        )


def blocked(exclude=None):
    return {
        (a["node"], i)
        for a in rows("node IS NOT NULL AND cards!='[]'")
        if a["id"] != exclude
        and a["state"] not in DONE | {"held", "interrupted", "collecting", "cleaning", "waiting"}
        and not (directory(a) / "ended").exists()
        for i in json.loads(a["cards"])
    }


def summary(data, sel, ident=None):
    s = sel["spec"]
    size = data["count"]
    temp = dict(s, id=str(ident or "ID"), cards=list(range(size)))
    argv, _ = command(temp, P("$JOB"), "<allocated>")
    return dict(
        reservations=sel.get("reservations", []),
        environment=s.get("environment"),
        budget=s.get("budget"),
        logical=list(range(len(s["cards"]))),
        inputs=s.get("transfer_plan", {}),
        decisions=dict(
            data.get("decisions", {}), env=(s.get("environment") or {}).get("origin", "default")
        ),
        bindings={
            k: dict(
                ref=data["bindings"][k],
                state="verified" if s["strict"] and v["files"] else "reachable",
            )
            for k, v in s["resources"].items()
        },
        cwd=s["cwd"],
        resolution=list(itertools.islice(s.get("route", {}).get("paths", {}).items(), 20)),
        project=data["project"],
        target=data["on"],
        node=sel["node"],
        cards=s["cards"],
        requested=size,
        available=sel["available"],
        busy=sel["busy"],
        policy=data["busy"],
        timeout=s["timeout"],
        vars=preferences.public_vars({**s["env"], **s.get("literal_vars", {})}),
        env=data["env"],
        python=s["python"],
        launcher=s["launcher"],
        command=argv,
        outputs=[v["path"] for v in s.get("destinations", {}).values()] or s["outputs"],
        resources={k: x["path"] for k, x in s["resources"].items()},
        source_files=len(data["files"]),
        source_bytes=data["bytes"],
        include=data["extra_files"],
        warnings=data["warnings"],
    )


def submit(a):
    data = build(a)
    if a.cmd == "plan" or a.dry_run:
        return summary(data, candidate(data, blocked(), data["spec"]["strict"]))
    fp = digest(data)
    if a.key:
        prev = rows("request=?", (a.key,))
        if prev:
            need(prev[0]["fingerprint"] == fp, "same request key, different content", "CONFLICT")
            return dict(
                id=prev[0]["id"],
                state=prev[0]["state"],
                reused=True,
                **read(directory(prev[0]) / "summary"),
            )
    sel = candidate(data, blocked())
    ctx = sel["runtime"]
    if ctx and not ctx["ready"]:
        if not a.allow_prepare:
            e = Problem(
                "ENV_PREPARATION_REQUIRED",
                "review plan, then authorize --allow-prepare or env sync --apply",
            )
            e.details = summary(data, sel)
            e.next = PROGRAM + " env sync " + sel["node"] + " --env-mode " + ctx["method"]
            raise e
        if not a.json:
            print(
                "Offline preparation",
                sel["node"],
                ctx["method"],
                ctx["location"],
                "bytes upload",
                ctx["upload_bytes"],
                "peak",
                ctx["peak"],
                "download 0, existing environment unchanged",
                flush=True,
            )
    if sel.get("bound"):
        data["runtime"]["bound"] = sel["bound"]
    if getattr(a, "picked_node", sel["node"]) != sel["node"]:
        raise Problem("ENV_AMBIGUOUS", "specify the selected node explicitly with --on")
    if sel["busy"] and data["busy"] == "fail":
        raise Problem("BUSY", "target busy: " + data["on"])
    w = work()
    direct = sel["spec"].get("direct") and data["on"].split(":")[0] != "auto"
    capacity(
        w,
        (0 if direct else data["bytes"])
        + data["spec"]["peak"]
        + sel["spec"]["transfer_plan"]["staged_bytes"],
        data["spec"]["reserve"],
    )
    if getattr(a, "save_alias", None):
        environments.save(
            a.save_alias, sel["node"] + ":" + ctx["python"], data["runtime"]["source"]["exe"], False
        )
    if a.remember:
        import selection

        selection.remember(nodes()[sel["node"]], data["runtime"], ctx, a.remember)
    uid = secrets.token_hex(16)
    d = w / "submissions" / uid
    d.mkdir()
    (d / "files").mkdir()
    t = time.monotonic()
    frozen = {}
    for k, signature0 in data["files"].items():
        src = P(data["external"].get(k, P(data["source"]) / k))
        need(signature(src) == signature0, "changed source " + k, "CHANGED")
        if direct:
            if k in data["pins"]:
                need(stamp(src)[1] == data["pins"][k], "local pin mismatch", "CHECKSUM")
            continue
        dst = d / "files" / k
        copy(src, dst)
        need(signature(src) == signature0, "changed source " + k, "CHANGED")
        frozen[k] = stamp(dst)
        if k in data["code_fingerprints"]:
            need(
                frozen[k] == data["code_fingerprints"][k],
                "code changed during submission",
                "CHANGED",
            )
        if k in data["pins"]:
            need(frozen[k][1] == data["pins"][k], "frozen input changed " + k, "CHECKSUM")
    data["spec"].update(files=frozen, id=uid)
    data.update(token=secrets.token_hex(16), snapshot_seconds=round(time.monotonic() - t, 4))
    write(d / "request", data)
    preview = summary(data, sel)
    write(d / "summary", preview)
    flushdir(d)
    flushdir(d.parent)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if a.key:
            prev = c.execute("SELECT * FROM jobs WHERE request=?", (a.key,)).fetchone()
            if prev:
                need(prev["fingerprint"] == fp, "conflicting concurrent request", "CONFLICT")
                return dict(
                    id=prev["id"],
                    state=prev["state"],
                    reused=True,
                    **read(directory(prev) / "summary"),
                )
        now = time.time()
        note = "waiting for " + data["on"] if sel["busy"] else ""
        target = data["on"].split(":")[0]
        i = c.execute(
            "INSERT INTO jobs(uuid,request,fingerprint,project,origin,target,node,state,note,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                uid,
                a.key,
                fp,
                data["project"],
                data["source"],
                data["on"],
                None if target == "auto" else target,
                "queued",
                note,
                now,
                now,
            ),
        ).lastrowid
        c.execute("INSERT INTO events VALUES (?,?,?,?,?)", (i, now, "queued", "", note))
    try:
        start()
    except Exception:
        preview["warnings"].append("job accepted; run " + PROGRAM + " service start")
    return dict(id=i, state="queued", **preview)


def job_rpc(a, op, **params):
    d = directory(a)
    req = read(d / "request")
    n = read(d / "node")
    return rpc(n, op, id=a["uuid"], token=req["token"], **params)


def stats(d, **kv):
    p = d / "stats"
    curr = read(p) if p.is_file() else {}
    write(p, dict(curr, **kv))


def stage(a, data, n, p):
    d = directory(a)
    uid = a["uuid"]
    r = P(n["volume"]["work"]) / "jobs" / uid
    t = time.monotonic()
    info = job_rpc(
        a,
        "prepare",
        files=p["files"] if n["ssh"] else {},
        cacheable=p["cacheable"],
        bytes=(sum(v[0] for v in p["files"].values()) if n["ssh"] else 0) + p["peak"],
        reserve=p["reserve"],
    )
    if n["ssh"]:
        tx = transfer(n, d / "files", r / "files", info["needed"], True)
        actual = dict(code=0, model=0, data=0)
        for file in info["needed"]:
            kind = data.get("categories", {}).get(file, "code")
            if file.startswith(".gpujob-inputs/extra/"):
                kind = (
                    "model"
                    if file.endswith((".pt", ".pth", ".bin", ".safetensors", ".ckpt", ".onnx"))
                    else "data"
                )
            actual[kind] += p["files"][file][0]
        stats(
            d,
            actual_payload=actual,
            wire_bytes=None,
            push_bytes=info["bytes"],
            cache_saved=sum(v[0] for v in p["files"].values()) - info["bytes"],
            push=tx,
        )
    else:
        # Explicit containers still need an isolated bind mount.
        if not p.get("direct") and (d / "files").exists():
            need(not any((r / "files").iterdir()), "nonempty local workspace")
            os.rename(str(d / "files"), str(r / "files"))
            flushdir(r)
            flushdir(d)
        stats(d, push_bytes=0, direct=bool(p.get("direct")))
    stats(d, stage_seconds=round(time.monotonic() - t, 3))
    write(d / "staged", True)


def sync_log(a, n, r, d, force=False):
    if not n["ssh"]:
        return
    dest = work() / "pending" / a["uuid"]
    dest.mkdir(exist_ok=True)
    p = dest / "logs/run.log"
    if force or not p.exists() or time.time() - p.stat().st_mtime >= 5:
        transfer(n, r, dest, ["logs/run.log", "logs/stdout.log", "logs/stderr.log"], False)


def check_receipt(dest, z):
    return delivery.check(dest, z)


def receive(a, d, n, p, r, item):
    key, sha = item["key"], item["sha"]
    stream = "step" in item
    need(re.fullmatch("[a-f0-9]{64}", sha), "invalid digest")
    src = output_dir(r, p, p["outputs"][0])
    if stream:
        need(key in p["checkpoint_streams"], "unexpected stream")
        src = src / "gpujob-stream" / rel(key)
        base = safe(delivery.live_base(p) / "checkpoints" / key)
        marker = "publish.json"
    else:
        need(key in p["publish"], "unexpected marker")
        base = safe(delivery.live_base(p) / "published" / rel(key))
        marker = key
    base.mkdir(parents=True, exist_ok=True)
    head = base / "head.json"
    prev = read(head) if head.is_file() else {}
    if prev.get("sha256") == sha and not stream:
        return
    if stream and prev.get("sha256") != sha:
        need(item["step"] > prev.get("step", -1), "nonmonotonic stream")
    target = safe(base / sha)
    files = item["files"]
    need(files[marker][1] == sha, "wrong marker", "CHECKSUM")
    if not target.exists():
        capacity(work(), sum(x[0] for x in files.values()), p["reserve"])
        tmp = safe(base / (".partial-" + sha))
        tmp.mkdir(exist_ok=True)
        transfer(n, src, tmp, list(files), False)
        verify(tmp, files)
        for k in files:
            with (tmp / rel(k)).open("rb") as h:
                os.fsync(h.fileno())
            flushdir((tmp / k).parent)
        flushdir(tmp)
        tmp.rename(target)
        flushdir(base)
    verify(target, files)
    note = dict(job=a["uuid"], stream=key, step=item.get("step"), sha256=sha)
    write(head, note)
    if stream:
        ack = job_rpc(a, "ack", live=digest(p), key=key, sha=sha, step=item["step"])
        need(ack == note, "bad stream acknowledgement", "CHECKSUM")


def check_streams(a, d, p, z):
    if z["final"]["state"] != "success":
        return
    for key, cap in p.get("checkpoint_streams", {}).items():
        base = safe(delivery.live_base(p) / "checkpoints" / rel(key))
        head = read(safe(base / "head.json"))
        sha = head["sha256"]
        need(
            re.fullmatch("[a-f0-9]{64}", sha)
            and head["job"] == a["uuid"]
            and head["stream"] == key,
            "bad stream receipt",
        )
        sig, doc, parts = marker_record(base / sha / "publish.json", cap)
        need(sig[1] == sha and head["step"] == doc["step"], "bad checkpoint marker", "CHECKSUM")
        verify(base / sha, parts)
        ack = "files/" + p["outputs"][0] + "/gpujob-acks/" + key + "/" + sha + ".json"
        need(
            z["files"].get(ack)
            == [len(encoded(head)) + 1, hashlib.sha256(encoded(head) + b"\n").hexdigest()],
            "missing stream acknowledgement",
            "CHECKSUM",
        )


def publish(a, d, n, p, r, z):
    check_streams(a, d, p, z)
    w = work()
    dest = archive(a)
    start_time = time.monotonic()
    if not dest.exists():
        tmp = safe(w / "pending" / a["uuid"])
        tmp.mkdir(exist_ok=True)
        tx, amount = delivery.deliver(a, n, p, r, z, tmp)
        stats(d, pull=tx, pull_bytes=amount)
        write(tmp / "receipt.json", z)
        write(
            tmp / "execution.json",
            dict(id=a["id"], node=n["name"], plan=p, stats=read(d / "stats")),
        )
        flushdir(tmp)
        guard(local()["volume"])
        need(not dest.exists(), "result exists", "CONFLICT")
        os.rename(str(tmp), str(dest))
        flushdir(dest.parent)
    check_receipt(dest, z)
    write(d / "receipt", z)
    stats(d, collect_seconds=round(time.monotonic() - start_time, 3))


def finish(a, d, n, p, r, params):
    i = a["id"]
    dest = archive(a)
    if not (d / "receipt").exists():
        if dest.exists():
            # A crash after the rename must not cause re-execution.
            z = read(safe(dest / "receipt.json"))
            need(
                z["receipt"]
                == digest([a["uuid"], read(d / "request")["token"], z["files"], z["final"]]),
                "wrong recovered receipt",
                "CHECKSUM",
            )
            check_receipt(dest, z)
            write(d / "receipt", z)
        else:
            z = job_rpc(a, "manifest", **params)
            need("receipt" in z, "missing workspace before receipt", "INTERRUPTED")
            publish(a, d, n, p, r, z)
    z = read(d / "receipt")
    check_streams(a, d, p, z)
    change(i, "cleaning")
    check_receipt(dest, z)
    ack = job_rpc(a, "clean", receipt=z["receipt"], files=z["files"], **params)
    need(ack["state"] == "absent", "cleanup not confirmed", "CLEANUP")
    write(d / "clean", dict(time=time.time(), state="absent", receipt=z["receipt"]))
    if (d / "files").exists():
        # Only discard verified input copies owned by this submission.
        try:
            snapshot = safe(d / "files")
            no_mounts(snapshot)
            need(
                tree(snapshot) == p["files"] and shutil.rmtree.avoids_symlink_attacks,
                "snapshot differs; keeping",
            )
            shutil.rmtree(str(snapshot))
        except (Problem, OSError) as e:
            stats(d, snapshot_retained=str(e))
    rc = z["final"]["exit_code"]
    code = (
        "BUSY"
        if rc is None and z["final"]["state"] == "failed"
        else ""
        if rc in (0, None)
        else "TOOL_LAUNCH"
        if z["final"].get("tool_error")
        else "EXIT_" + str(rc)
    )
    change(i, z["final"]["state"], read(dest / "delivery.json")["output"], code=code)


def allocate(a, data, d):
    i = a["id"]
    if a["cancel"]:
        change(i, "cancelled", "before dispatch")
        return
    sel = candidate(data, blocked(i))
    ctx = sel.get("runtime")
    if not sel["busy"] and ctx and not ctx["ready"]:
        change(i, "preparing", "environment " + ctx["method"], cards="[]")
        need(
            data["runtime"].get("allow_prepare"),
            "preparation not authorized",
            "ENV_PREPARATION_REQUIRED",
        )
        try:
            info = environments.prepare(nodes()[sel["node"]], ctx)
        except Problem as exc:
            if exc.code in ("LINK", "MOUNT", "SPACE", "TRANSFER", "BUSY"):
                raise
            raise Problem("ENV_PREPARATION_FAILED", str(exc))
        stats(d, preparation=info)
        change(i, "queued", "environment verified")
        return
    with (work() / "dispatch.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if not sel["busy"] and any((sel["node"], ix) in blocked(i) for ix in sel["spec"]["cards"]):
            sel["busy"] = True
        if sel["busy"]:
            if data["busy"] == "fail":
                change(i, "failed", "busy before staging", "BUSY", cards="[]")
            else:
                change(
                    i,
                    "queued",
                    "waiting for " + data["on"] + "; %d available" % len(sel["available"]),
                    delay=6,
                    cards="[]",
                )
            return
        n = nodes()[sel["node"]]
        p = sel["spec"]
        mappings.freeze_extra(d, p, sel.get("sources", {}))
        if not n["ssh"]:
            p["cacheable"] = []
        write(d / "node", n)
        write(d / "plan", p)
        stats(
            d,
            environment=p.get("environment"),
            inputs=p.get("transfer_plan", {}),
            snapshot_seconds=data["snapshot_seconds"],
            allocated_at=time.time(),
        )
        change(i, "staging", node=sel["node"], cards=json.dumps(p["cards"]))


def tick(i):
    a = job(i)
    d = directory(a)
    data = read(d / "request")
    if a["state"] in STOP:
        return
    if a["state"] in ("queued", "preparing") or not (d / "plan").exists():
        allocate(a, data, d)
        return
    n = read(d / "node")
    p = read(d / "plan")
    r = P(n["volume"]["work"]) / "jobs" / a["uuid"]
    params = dict(plan=p, extra=[], accept_empty=False)
    if (d / "recovery").exists():
        params.update(read(d / "recovery"))
    if (d / "ended").exists() or (d / "receipt").exists() or archive(a).exists():
        finish(a, d, n, p, r, params)
        return
    if not (d / "staged").exists():
        if a["cancel"] and job_rpc(a, "state")["state"] == "absent":
            change(i, "cancelled", "before transfer")
            return
        stage(a, data, n, p)
        change(i, "starting")
        return
    live = digest(p) if p.get("publish") or p.get("checkpoint_streams") else None
    z = job_rpc(a, "cancel" if a["cancel"] else "state", live=live)
    state = z["state"]
    if state == "absent":
        raise Problem("INTERRUPTED", "workspace absent without receipt")
    if state == "finished":
        write(d / "ended", z["final"])
        if not z["final"]["start"] and z["final"]["state"] == "cancelled":
            write(d / "recovery", dict(extra=[], accept_empty=True))
        change(i, "collecting")
        return
    if state == "running":
        if not (d / "launch-proof").exists():
            write(d / "launch-proof", z["proof"])
        change(i, "running", delay=2)
        for item in z.get("publications", []):
            receive(a, d, n, p, r, item)
        sync_log(a, n, r, d)
        return
    if state == "launching":
        change(i, "starting", delay=1)
        return
    if state == "prepared":
        need(not (d / "started").exists(), "unknown launch; no retry", "INTERRUPTED")
    if state == "waiting":
        if data["busy"] == "fail":
            job_rpc(a, "cancel", busy_fail=True)
            write(d / "recovery", dict(extra=[], accept_empty=True))
            return
        with (work() / "dispatch.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            expr = (
                n["name"] + ":auto:" + str(data["count"])
                if data["on"].startswith("auto:")
                else data["on"]
            )
            sel = candidate(dict(data, on=expr), blocked(i))
            if sel["busy"]:
                change(i, "waiting", "waiting after upload", delay=6, cards="[]")
                return
            p.update(cards=sel["spec"]["cards"], uuids=sel["spec"]["uuids"])
            write(d / "plan", p)
            change(i, "starting", cards=json.dumps(p["cards"]))
    need(state in ("prepared", "waiting"), "uncertain state", "INTERRUPTED")
    if job(i)["cancel"]:
        return
    job_rpc(a, "start", plan=p)
    write(d / "started", time.time())
    change(i, "starting", delay=1)


def cycle(i):
    try:
        handle = lock(directory(job(i)) / "task.lock")
    except Problem:
        return
    try:
        tick(i)
    except Exception as e:
        a = job(i)
        d = directory(a)
        code = getattr(e, "code", "IO")
        state = "interrupted" if code == "INTERRUPTED" else "held"
        retry = a["retries"] + 1
        if code in ("LINK", "TRANSFER", "BUSY") and retry <= 5:
            state = "retry"
        if (d / "ended").exists() and code in (
            "MOUNT",
            "EXTRA",
            "EMPTY",
            "MISSING_OUTPUT",
            "CONFLICT",
            "CHECKSUM",
        ):
            try:
                n = read(d / "node")
                sync_log(a, n, P(n["volume"]["work"]) / "jobs" / a["uuid"], d, True)
            except Exception:
                pass
        change(
            i, state, str(e)[:1024], code, min(90, 2**retry if retry < 7 else 90), retries=retry
        )
    finally:
        handle.close()


def alive():
    path = work() / "scheduler.lock"
    if not path.exists():
        return False
    # Status must also work under a read-only bind mount.
    with safe(path).open("rb") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def start():
    w = work()
    with lock(w / "startup.lock", True):
        if alive():
            return
        stop = w / "scheduler.stop"
        if stop.exists():
            stop.unlink()
        need(shutil.which("tmux"), "install tmux or launch service foreground", "SERVICE")
        cmd = shlex.quote(str(BIN)) + " service foreground >> " + shlex.quote(str(LOG)) + " 2>&1"
        sp.run(
            [
                "tmux",
                "-f",
                "/dev/null",
                "-S",
                str(w / "tmux.sock"),
                "new-session",
                "-d",
                "-s",
                "scheduler",
                cmd,
            ],
            check=True,
            stdin=sp.DEVNULL,
        )
        for _ in range(50):
            if alive():
                return
            time.sleep(0.1)
        raise Problem("SERVICE", "check " + str(LOG))


def stop():
    if not alive():
        return
    write(work() / "scheduler.stop", True)
    for _ in range(80):
        if not alive():
            return
        time.sleep(0.25)
    raise Problem("SERVICE", "waiting for transfers; workers continue independently")


def daemon():
    w = work()
    with lock(w / "scheduler.lock"):
        scheduler_loop(w)


def scheduler_loop(w):
    write(
        w / "scheduler.json",
        dict(boot=BOOT, pid=os.getpid(), birth=birth(os.getpid()), start=time.time()),
    )
    running = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        while True:
            try:
                work()
                if (w / "scheduler.stop").exists():
                    return
                for i in list(running):
                    if running[i].done():
                        future = running.pop(i)
                        if future.exception():
                            print(str(future.exception())[:200], flush=True)
                for a in sorted(rows("due<=?", (time.time(),)), key=lambda v: (v["due"], v["id"])):
                    if len(running) >= 5:
                        break
                    if a["state"] not in STOP and a["id"] not in running:
                        running[a["id"]] = pool.submit(cycle, a["id"])
            except Exception as e:
                print(time.time(), str(e)[:200], flush=True)
                time.sleep(10)
            time.sleep(0.7)


def recover(i, extra=(), accept_empty=False, cancel=False):
    a = job(i)
    d = directory(a)
    if a["state"] in DONE:
        return a
    if extra or accept_empty:
        need(
            (d / "ended").is_file() and not (d / "receipt").exists() and not archive(a).exists(),
            "only change a retained, finished collection",
            "CONFLICT",
        )
        prev = read(d / "recovery") if (d / "recovery").exists() else {}
        write(
            d / "recovery",
            dict(
                extra=sorted(set(prev.get("extra", [])) | {rel(k) for k in extra}),
                accept_empty=accept_empty or prev.get("accept_empty", False),
            ),
        )
    if a["state"] == "interrupted":
        raise Problem(
            "INTERRUPTED",
            "inspect retained job " + a["uuid"] + "; automatic re-execution forbidden",
        )
    with db() as c:
        c.execute(
            "UPDATE jobs SET due=0,retries=0,cancel=max(cancel,?),state=CASE WHEN state='held' THEN 'retry' ELSE state END WHERE id=?",
            (int(cancel), i),
        )
    start()
    return job(i)


def wait_for(i, timeout=0):
    t = time.monotonic()
    while True:
        a = job(i)
        if a["state"] in STOP:
            return a
        if timeout and time.monotonic() - t > timeout:
            raise Problem("PENDING", "job is still active")
        time.sleep(0.6)


def log_file(a):
    dest = archive(a)
    if dest.exists():
        return dest / "logs/run.log"
    if a["node"] == settings()["local"]:
        return work() / "jobs" / a["uuid"] / "logs/run.log"
    return work() / "pending" / a["uuid"] / "logs/run.log"


def display_logs(i, lines, follow, js, stream=None):
    offset = None
    while True:
        a = job(i)
        path = log_file(a)
        if stream:
            path = path.with_name(stream + ".log")
        if path.is_file():
            with safe(path).open("rb") as f:
                length = path.stat().st_size
                first = offset is None
                f.seek(max(0, length - 262144) if first else (offset if offset <= length else 0))
                data = f.read().decode(errors="replace")
                offset = f.tell()
                if first:
                    data = "".join(data.splitlines(True)[-lines:])
                if js:
                    print(
                        json.dumps(
                            dict(schema=1, id=i, log=data, state=a["state"]), ensure_ascii=False
                        ),
                        flush=True,
                    )
                elif data:
                    print(data, end="", flush=True)
        elif not follow:
            if js:
                print(json.dumps(dict(schema=1, id=i, log="", state=a["state"])))
            else:
                print("No log yet · " + a["state"])
        if not follow or a["state"] in STOP:
            return
        time.sleep(1)
