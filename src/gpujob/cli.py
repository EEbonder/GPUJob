"""Human CLI and a stable JSON command envelope."""
import concurrent.futures
import argparse
import json
import secrets
import shlex
import sys
from pathlib import Path as P

sys.path.insert(0, str(P(__file__).resolve().parent))
from worker import Problem, copy, need, read, rel, safe, stamp, verify
from config import (
    CFG,
    PROGRAM,
    VERSION,
    bind_env,
    bind_resource,
    name,
    nodes,
    provision,
    push_resource,
    registry,
    rpc,
    save_toml,
    toml,
    transfer,
    work,
)
from preferences import interactive
from scheduler import (
    DONE,
    alive,
    archive,
    blocked,
    check_receipt,
    daemon,
    db,
    directory,
    display_logs,
    job,
    job_rpc,
    recover,
    rows,
    start,
    stop,
    submit,
    wait_for,
)


import cluster
import selection
import config
import delivery


def parser():
    p = argparse.ArgumentParser(prog=PROGRAM, description="GPUJob · SSH GPU jobs, one node per run")
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument("--json", action="store_true", help="JSON result or JSON Lines for logs -f")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser(
        "config",
        help="Settings / 设置",
        description="Settings / 设置 · language (auto, zh-CN, en), on_busy (queue, fail), timeout (0..2147483647 s), vars.NAME",
        epilog="config set on_busy fail · config unset timeout · config get --json · 仅终端打开菜单，非交互只读 / Interactive menu in a TTY, otherwise read-only by default.",
    )
    s.add_argument("op", nargs="?", choices=["get", "set", "unset", "apply", "reset"])
    s.add_argument("key", nargs="?", help="Setting / 设置项")
    s.add_argument("value", nargs="?", help="New value / 新值")
    s.add_argument("--project", metavar="DIR", help="Explicit project / 显式选择项目目录")
    s.add_argument("--entry", help="Query script or task / 查询脚本或任务")
    s.add_argument("--replace", action="store_true", help="Confirm variable override / 确认覆盖项目变量")
    s.add_argument("--no-input", action="store_true", help="Local summary / 只读本地摘要")
    s.add_argument("--on", help="Project target or ask / 项目目标或 ask")
    s.add_argument("--busy", dest="on_busy", choices=["queue", "fail"])
    s.add_argument("--timeout", help="Job timeout / 运行超时 30s, 20m, 2h, 0")
    s.add_argument("--env")
    s.add_argument("--launcher", choices=["python", "torchrun", "bash", "argv"])
    for flag, dest in (
        ("out", "outputs"),
        ("required", "required"),
        ("arg", "args"),
        ("include", "include"),
        ("bind", "bind"),
    ):
        s.add_argument("--" + flag, dest=dest, action="append", help="Repeatable / 可重复")
    s.add_argument("--clear", action="append", default=[], help="Inherit a field / 清除覆盖")
    s.add_argument("--preview", action="store_true", help="Preview changes only / 仅预览")
    s.add_argument("--plan", metavar="SCRIPT", help="Check draft, no write / 草稿预检")
    s.add_argument("--expect", help="Match revision / 版本冲突检查")
    s.add_argument("--write-project", action="store_true", help="Create gpujob.toml / 新建项目文件")
    s = sub.add_parser("discover")
    s.add_argument("--ssh-config", default="")
    s.add_argument("--check")
    s = sub.add_parser("add")
    s.add_argument("name")
    s.add_argument("--ssh")
    s.add_argument("--ssh-config", default="")
    s.add_argument("--local-name", default="local")
    s.add_argument("--local-work")
    s.add_argument("--identity", help="Remote path identity from init --probe / 远端目录身份")
    s.add_argument("--work")
    s.add_argument("--allow-root-fs", action="store_true")
    s.add_argument("-y", "--yes", action="store_true")
    sub.add_parser("servers")
    sub.add_parser("remove").add_argument("name")
    s.add_argument("--no-input", action="store_true")
    s = sub.add_parser("init", description="Select private work roots / 选择专属工作目录")
    s.add_argument("--name", default="local")
    s.add_argument("--work")
    s.add_argument("--probe", action="store_true", help="Read-only work paths / 只读候选")
    s.add_argument("--ssh")
    s.add_argument("--ssh-config", default="")
    s.add_argument("--identity", help="Expected path identity / 复核目录身份")
    s.add_argument("--no-input", action="store_true")
    s.add_argument("--allow-root-fs", action="store_true")
    s = sub.add_parser("node")
    s.add_argument("op", choices=["add", "list", "update"])
    s.add_argument("name", nargs="?")
    s.add_argument("--ssh")
    s.add_argument("--ssh-config", default="")
    s.add_argument("--work")
    s.add_argument("--allow-root-fs", action="store_true")
    s = sub.add_parser("service")
    s.add_argument("op", choices=["start", "stop", "restart", "status", "foreground"])

    def env_flags(s):
        s.add_argument(
            "--strict-env",
            action="store_true",
            help="require pinned or source-matched key versions",
        )
        s.add_argument("--env-mode", choices=["auto", "mapped", "pack", "rebuild", "docker"])
        s.add_argument("--wheelhouse")
        s.add_argument("--image")

    for cmd in ("env", "resource"):
        s = sub.add_parser(cmd)
        s.add_argument(
            "op",
            choices=["list", "add"]
            + (
                ["push"]
                if cmd == "resource"
                else [
                    "inspect",
                    "map",
                    "unmap",
                    "check",
                    "cache",
                    "prune",
                    "sync",
                    "builder",
                    "info",
                    "discover",
                    "refresh",
                    "root",
                    "remember",
                    "forget",
                    "match",
                    "diff",
                ]
            ),
        )
        if cmd == "env":
            env_flags(s)
            s.add_argument("--env")
            s.add_argument("--budget", action="append", default=[])
            s.add_argument("--entry", help="scope to a project entry or named task")
            s.add_argument("--require", action="append", default=[])
            s.add_argument("--replace", action="store_true")
            s.add_argument("--apply", action="store_true")
        s.add_argument("name", nargs="?")
        if cmd == "env":
            s.add_argument("target", nargs="?")
        s.add_argument("--local")
        s.add_argument("--node", action="append", default=[])
        if cmd == "resource":
            s.add_argument("--to")
            s.add_argument("--manifest")
    s = sub.add_parser("map")
    s.add_argument("op", choices=["add", "list", "check", "remove"])
    s.add_argument("name", nargs="?")
    s.add_argument("source", nargs="?")
    s.add_argument("dest", nargs="*")
    s.add_argument("--node")
    s.add_argument("--sample", type=int)
    s.add_argument("--manifest")
    s = sub.add_parser("project")
    s.add_argument("op", choices=["list", "add", "remove", "show"])
    s.add_argument("name", nargs="?")
    s.add_argument("--source", default=".")
    s.add_argument("--config")
    for cmd in ("status", "doctor"):
        s = sub.add_parser(cmd)
        s.add_argument("node", nargs="?")
        s.add_argument("-v", "--verbose", action="store_true")
    for cmd in ("run", "plan"):
        s = sub.add_parser(
            cmd,
            description="run SCRIPT --on NODE:auto:N -- ARG ...   |   run --on NODE:cpu -- python -m MODULE",
        )
        s.add_argument("entry", nargs="?", help="script or registered task")
        s.add_argument("--on", help="lab:auto:4, lab:0-3, lab:1,3, lab:cpu or auto:4")
        s.add_argument("--prefer")
        s.add_argument("--busy", choices=["queue", "fail"])
        s.add_argument(
            "--include",
            action="append",
            default=[],
            metavar="PATH",
            help="also send this ignored path, repeatable",
        )
        s.add_argument(
            "--out",
            action="append",
            metavar="DIR",
            help="replace collected output directories, repeatable",
        )
        s.add_argument("--verify", choices=["quick", "strict"], default="quick")
        s.add_argument("--launcher", choices=["python", "torchrun", "bash", "argv"])
        env_flags(s)
        for flag in ("input", "manifest", "budget", "path-env", "exclude"):
            s.add_argument("--" + flag, action="append", default=[])
        s.add_argument("--env")
        s.add_argument("--allow-prepare", action="store_true")
        s.add_argument("--remember", choices=["entry", "project"])
        s.add_argument("--no-input", action="store_true")
        s.add_argument("--dry-run", action="store_true")
        if cmd == "run":
            s.add_argument("--wait", action="store_true")
            s.add_argument("--key")
    s = sub.add_parser("jobs")
    s.add_argument("--all", action="store_true")
    s.add_argument("--key", help="Look up a request / 按请求键查账")
    sub.add_parser("history")
    s = sub.add_parser("rescue", help="copy selected retained files without cleaning or running")
    s.add_argument("id", type=int)
    s.add_argument("paths", nargs="+")
    s.add_argument("--to", required=True)
    for cmd in ("show", "logs", "wait", "result", "cancel", "recover", "collect"):
        s = sub.add_parser(cmd)
        s.add_argument(
            "id",
            type=lambda x: int(x) if x.isdigit() else x,
            nargs="?" if cmd in ("result", "recover") else None,
        )
        if cmd == "logs":
            s.add_argument("-f", "--follow", action="store_true")
            streams = s.add_mutually_exclusive_group()
            for k in ("stdout", "stderr"):
                streams.add_argument("--" + k, action="store_const", dest="stream", const=k)
            s.add_argument("-n", "--lines", type=int, default=40)
        if cmd in ("wait", "collect"):
            s.add_argument("--timeout", type=int, default=120)
        if cmd == "result":
            s.add_argument("--last", action="store_true")
            s.add_argument("--to")
            s.add_argument("--path", action="store_true")
        if cmd == "recover":
            s.add_argument(
                "--add",
                action="append",
                default=[],
                help="also collect a new relative file or directory",
            )
            s.add_argument(
                "--accept-empty",
                action="store_true",
                help="confirm empty declared directories; does not waive unknown files or checksum checks",
            )
    return p


def public(a):
    return dict(
        id=a["id"],
        project=a["project"],
        node=a["node"],
        target=a["target"],
        cards=json.loads(a["cards"]),
        state=a["state"],
        note=a["note"],
        code=a["code"],
        retries=a["retries"],
        created=a["created"],
        updated=a["updated"],
    )


def hint(code, i=None):
    base = PROGRAM
    lookup = dict(
        MOUNT="doctor",
        LINK="doctor",
        NODE="status",
        ENV="env list",
        GPU="status -v",
        SPACE="doctor",
        CONFIG="--help",
        SERVICE="service status",
        RESOURCE="resource list",
        BUSY="status",
        PATH="project list",
        TARGET="config",
        INVALID="run --help",
        LARGE="run --help",
    )
    if i:
        if code == "EMPTY":
            return f"{base} recover {i} --accept-empty"
        if code == "EXTRA":
            return f"{base} recover {i} --add <relative-path>"
        if code == "INTERRUPTED":
            return f"{base} show {i}"
        if code.startswith("EXIT_"):
            return f"{base} logs {i}"
        return f"{base} recover {i}"
    return base + " " + lookup.get(code, "doctor")


def detail(i):
    a = job(i)
    v = public(a)
    d = directory(a)
    with db() as c:
        v["history"] = [
            dict(x)
            for x in c.execute(
                "SELECT at,state,code,note FROM events WHERE id=? ORDER BY rowid", (i,)
            )
        ]
    for f in ("stats", "summary", "clean", "ended"):
        if (d / f).exists():
            v[f] = read(d / f)
    if (d / "plan").exists():
        p = read(d / "plan")
        if p.get("publish") or p.get("checkpoint_streams"):
            v["live"] = str(delivery.live_base(p))
        v.update(
            physical=p["cards"],
            uuids=p["uuids"],
            workspace=read(d / "node")["volume"]["work"] + "/jobs/" + a["uuid"],
        )
    if (d / "launch-proof").is_file():
        v["launch"] = read(d / "launch-proof")
    if (d / "receipt").exists():
        z = read(d / "receipt")
        v.update(receipt=z["receipt"], files=len(z["files"]), archive=str(archive(a)))
    end = v.get("ended", {})
    if end:
        v["exit_code"] = end.get("exit_code")
        v["failure_stage"] = (
            "tool"
            if end.get("tool_error")
            or (a.get("code") and a["state"] == "held" and end.get("exit_code") == 0)
            else "program"
            if end.get("exit_code") and end.get("state") == "failed"
            else end.get("state")
            if end.get("state") != "success"
            else None
        )
    elif a["code"]:
        v["failure_stage"] = "preparation" if a["code"].startswith("ENV") else "tool"
    if a["code"]:
        v["next"] = hint(a["code"], i)
        if a["code"] == "ENV_CHANGED":
            v["next"] = (
                PROGRAM
                + " show "
                + str(i)
                + " --json (review environment before any new submission)"
            )
        if a["code"] in ("EXTRA_ROOT", "INTERRUPTED"):
            v["next"] = f"{PROGRAM} rescue {i} files --to ./rescued-{i}"
        if a["code"] == "EXTRA" and "undeclared work files: " in a["note"]:
            names = a["note"].split("undeclared work files: ", 1)[1].split(", ")
            if any("[scratch]" in k for k in names):
                v["next"] = (
                    f"{PROGRAM} rescue {i} "
                    + shlex.quote(names[0].replace(" [scratch]", ""))
                    + f" --to ./rescued-{i}"
                )
            else:
                v["next"] = (
                    PROGRAM
                    + " recover "
                    + str(i)
                    + " "
                    + " ".join("--add " + shlex.quote(k) for k in names)
                )
    return v


def inspect_nodes(a):
    selected = nodes()
    if a.node:
        a.node = config.node_key(a.node)
        selected = {a.node: selected[a.node]}
    busy = blocked()

    def probe(x):
        key, n = x
        try:
            z = rpc(n, "probe", gpu=True)
            for v in z["devices"]:
                if "gpu_pool" in n and v["index"] not in n["gpu_pool"]:
                    v["state"] = "restricted"
                if (key, v["index"]) in busy and v["state"] == "idle":
                    v["state"] = "reserved"
            return dict(name=key, **z)
        except Exception as e:
            return dict(name=key, error=str(e), code=getattr(e, "code", "NODE"))

    with concurrent.futures.ThreadPoolExecutor(len(selected)) as pool:
        return dict(
            nodes=list(pool.map(probe, selected.items())), scheduler=alive(), version=VERSION
        )


def plan_args(script):
    a = parser().parse_args(["plan", script, "--no-input"])
    a.extra = []
    return a


def submit_run(a):
    from worker import lock
    from profiles import state, locate

    quick = False
    while True:
        try:
            with lock(CFG / "register.lock", True):
                if quick:
                    need(
                        state(locate()[0])["revision"] == quick, "configuration changed", "CONFLICT"
                    )
                return submit(a)
        except Exception as exc:
            if quick:
                from project_menu import ui_message

                try:
                    accepted = rows("request=?", (a.key,))
                except Exception:
                    message = ui_message("check_key")
                else:
                    message = (
                        ui_message("found_key").format(accepted[0]["id"])
                        if accepted
                        else ui_message("saved_only")
                    )
                print(message, file=sys.stderr)
                raise
            if not isinstance(exc, Problem) or not interactive(a):
                raise
            choice = getattr(exc, "details", {}).get("requires_choice")
            if (
                a.entry
                and (exc.code == "TARGET" or (choice and not a.env))
                and not state(locate()[0])["configured"]
            ):
                from project_menu import quick_setup

                quick = quick_setup(a)
                if not quick:
                    return None
            elif (
                choice
                and not getattr(a, "menu_selected", False)
                and (not a.env or exc.code == "ENV_AMBIGUOUS")
            ):
                selection.menu(a, exc)
            else:
                raise


def run_cli(a):
    cmd = a.cmd
    if cmd == "config":
        import preferences

        return preferences.command(a)
    if cmd == "discover":
        return cluster.discover(a)
    if cmd == "add":
        return cluster.add(a)
    if cmd == "servers":
        return {k: n["volume"]["work"] for k, n in nodes().items()}
    if cmd == "remove":
        return cluster.remove(a.name)
    if cmd == "init":
        return cluster.init(a, interactive(a))
    if cmd == "env" and a.op == "inspect":
        import environments

        return environments.cli(a)
    work()
    if cmd == "env" and (a.op not in ("add", "list") or a.op == "list" and a.name):
        import environments

        return environments.cli(a)
    if cmd == "map":
        import mappings

        return mappings.manage(a)
    if cmd == "node":
        if a.op == "list":
            return {k: n["volume"]["work"] for k, n in nodes().items()}
        if a.op == "add":
            need(a.work, "provide --work")
        alias = name(a.name)
        if a.op == "update":
            need(not cluster.active(alias), "worker has unfinished jobs", "BUSY")
        host = nodes()[alias]["ssh"] if a.op == "update" else a.ssh or alias
        n = provision(alias, host, a.work, a.ssh_config, a.allow_root_fs, a.op == "update")
        return dict(node=alias, work=n["volume"]["work"])
    if cmd in ("env", "resource"):
        if a.op == "list":
            return registry(cmd if cmd == "env" else "resources")
        name(a.name)
        if a.op == "push":
            return push_resource(a.name, a.to)
        need(a.local, "provide --local")
        if cmd == "env":
            return bind_env(a.name, a.local, a.node)
        return bind_resource(a.name, a.local, a.node, a.manifest)
    if cmd == "project":
        if a.op == "list":
            return {k: v["source"] for k, v in registry("projects").items()}
        p = CFG / "projects" / (name(a.name) + ".toml")
        if a.op == "show":
            import preferences

            return preferences.public_profile(toml(p))
        if a.op == "remove":
            backup = CFG / "removed"
            backup.mkdir(exist_ok=True)
            p.rename(backup / (a.name + "-" + secrets.token_hex(6) + ".toml"))
            return dict(unregistered=a.name)
        root = safe(P(a.source).absolute())
        need(root.is_dir(), "source unavailable")
        need(
            not any(v["source"] == str(root) for v in registry("projects").values()),
            "already registered",
            "CONFLICT",
        )
        obj = toml(P(a.config).absolute()) if a.config else {}
        import preferences

        for section in preferences.sections(obj):
            for k, v in section.get("vars", {}).items():
                preferences.variable(k, v, section.get("resources", {}))
        save_toml(p, dict(obj, name=a.name, source=str(root)))
        return dict(profile=str(p))
    if cmd == "history" or isinstance(getattr(a, "id", None), str):
        import history

        return history.query(a)
    if cmd in ("status", "doctor"):
        return inspect_nodes(a)
    if cmd in ("plan", "run"):
        if cmd == "run" and not a.dry_run:
            return submit_run(a)
        return submit(a)
    if cmd == "jobs":
        if a.key:
            return [public(v) for v in rows("request=?", (a.key,))]
        return [public(v) for v in rows()[::-1][: None if a.all else 15]]
    if cmd == "service":
        if a.op == "foreground":
            return daemon()
        if a.op in ("stop", "restart"):
            stop()
        if a.op in ("start", "restart"):
            start()
        return dict(running=alive(), outstanding=sum(v["state"] not in DONE for v in rows()))
    if cmd == "show":
        return detail(a.id)
    if cmd == "logs":
        return display_logs(a.id, a.lines, a.follow, a.json, a.stream)
    if cmd == "wait":
        return detail(wait_for(a.id, a.timeout)["id"])
    if cmd == "cancel":
        recover(a.id, cancel=True)
        return public(job(a.id))
    if cmd == "recover":
        if a.id is None:
            need(not a.add and not a.accept_empty, "specify an ID for manual collection")
            start()
            return dict(
                running=True,
                retained=[v["id"] for v in rows() if v["state"] in ("held", "interrupted")],
            )
        recover(a.id, a.add, a.accept_empty)
        return public(job(a.id))
    if cmd == "collect":
        recover(a.id)
        return detail(wait_for(a.id, a.timeout)["id"])
    if cmd == "rescue":
        obj = job(a.id)
        need(obj["state"] in ("held", "interrupted"), "job not retained")
        d = directory(obj)
        n = read(d / "node")
        dest = safe(P(a.to).absolute())
        need(not dest.exists() and work() not in dest.parents, "choose a new external destination")
        z = job_rpc(obj, "salvage", paths=a.paths)
        need(z.get("files"), "no files selected")
        dest.mkdir(parents=True)
        transfer(n, P(n["volume"]["work"]) / "jobs" / obj["uuid"], dest, z["files"], False)
        verify(dest, z["files"])
        return dict(id=a.id, export=str(dest), verified=len(z["files"]), retained=True)
    if cmd == "result":
        if a.last:
            need(not a.id, "choose an ID or --last")
            matches = rows("origin=?", (str(P.cwd()),))
            need(matches, "no jobs submitted from this project root")
            a.id = matches[-1]["id"]
        need(a.id, "provide an ID or --last")
        a1 = job(a.id)
        d = directory(a1)
        dest = archive(a1)
        need(
            (d / "receipt").exists(),
            "results not published; " + PROGRAM + " show " + str(a.id),
            "PENDING",
        )
        z = read(d / "receipt")
        info = read(safe(dest / "delivery.json"))
        path = safe(info["output"])
        need(path.exists() or a.json, "result moved: " + str(path), "MISSING")
        if a.to:
            out = safe(P(a.to).absolute())
            need(not out.exists(), "export path exists", "CONFLICT")
            check_receipt(dest, z)
            out.mkdir()
            for k, v in z["files"].items():
                if k.startswith("files/"):
                    target = out / rel(k[6:])
                    copy(delivery.locate(dest, k, info), target)
                    need(stamp(target) == v, "export mismatch", "CHECKSUM")
            path = out
        if a.path and not a.json:
            print(path)
            return
        return dict(
            id=a.id,
            path=str(path),
            receipt_dir=str(dest),
            outputs=info["outputs"],
            state=a1["state"],
            clean=(d / "clean").exists(),
        )


def display(a, out):
    if out is None:
        return
    if a.json:
        failed = (
            (a.cmd in ("doctor", "status") and any("error" in n for n in out["nodes"]))
            or (a.cmd in ("collect", "wait") or a.cmd == "run" and a.wait and not a.dry_run)
            and out["state"] != "success"
        )
        result = {"schema": 1, "version": VERSION, "ok": not failed, "data": out}
        if failed:
            result["error"] = dict(
                code=out.get("code") or "INCOMPLETE",
                message=out.get("note") or "check returned state",
                next=out.get("next", PROGRAM + " doctor"),
            )
        print(json.dumps(result, ensure_ascii=False))
        return
    if a.cmd == "env" and a.op in ("list", "refresh", "discover") and a.name:
        print(
            out["node"],
            "·",
            "cached" if out["cached"] else "static inventory",
            "· env info NODE NAME to verify",
        )
        for row in out["items"]:
            print(
                row["name"],
                row["kind"],
                row.get("python_hint", "?"),
                row.get("packages", {}).get("torch", "-"),
                row["status"],
                row["path"],
            )
        for msg in out["warnings"]:
            print("Warning:", msg, file=sys.stderr)
        return
    if a.cmd == "add":
        print(out["name"], "ready", out["inventory"]["cpu"], out["work"], "·", out["next"])
        return
    if a.cmd == "discover":
        for row in out["hosts"]:
            print(row["ssh"], row["state"], ",".join(row["registered"]))
        print(out["next"])
        return
    if a.cmd in ("status", "doctor"):
        for n in out["nodes"]:
            if "error" in n:
                print(n["name"], n["code"], n["error"])
                continue
            dev = n["devices"]
            idle = [str(v["index"]) for v in dev if v["state"] == "idle"]
            print(
                "%-12s %d/%d idle   %-18s %.1f GiB free   %s"
                % (
                    n["name"],
                    len(idle),
                    len(dev),
                    ",".join(idle) or "-",
                    n["free"] / 2**30,
                    n["arch"],
                )
            )
            if a.verbose:
                for v in dev:
                    print(
                        "  {index} {state:11} {name} {used}/{total} MiB  {util}%  {uuid}".format(
                            **v
                        )
                    )
        print("Scheduler " + ("running" if out["scheduler"] else "stopped (auto-starts on submit)"))
        return
    if a.cmd in ("run", "plan") and "command" in out:
        label = "#" + str(out["id"]) if "id" in out else "PLAN"
        cards = ",".join(map(str, out["cards"])) or ("waiting" if out["busy"] else "cpu")
        print(
            f"{label} {out['target']} ({out['node']}:{cards} candidate) · {out['env']} [{out['python']}] · {shlex.join(out['command'])} · out={','.join(out['outputs'])}",
            flush=True,
        )
        if "id" not in out:
            print(
                "Policy",
                out["policy"],
                "· timeout",
                out["timeout"],
                "s · vars",
                ", ".join(out["vars"]) or "-",
            )
            print("Source", out["source_files"], "files,", out["source_bytes"], "bytes")
        if out.get("environment"):
            e = out["environment"]
            b = out["budget"]
            print(
                "Python",
                e["source"]["exe"],
                "→",
                e["python"],
                e.get("target", {}).get("python"),
                e.get("level"),
            )
            if e["source"].get("error"):
                print(
                    "Warning: source comparison unavailable:", e["source"]["error"], file=sys.stderr
                )
            for field in (
                "missing",
                "dependency_diff",
                "framework_diff",
                "limitations",
                "unconfirmed",
            ):
                if e.get(field):
                    print("Warning:", field, e[field], file=sys.stderr)
            if not e["ready"]:
                print(
                    "Offline preparation",
                    e["location"],
                    "upload",
                    e["upload_bytes"],
                    "bytes · peak",
                    e["peak"],
                    "bytes · download 0 · existing env unchanged",
                )
            print(
                "Environment",
                e["method"],
                "·",
                e["origin"],
                "·",
                ("ready" if e["ready"] else "preparation needed"),
                "· target bytes incl reserve",
                b["target_bytes"],
                "· ETA unknown",
            )
            print(
                "Logical upload estimate (bytes)",
                b.get("estimated_upload"),
                "· cache hits",
                b.get("cache_hits"),
            )
        if "inputs" in out:
            m = out["inputs"]
            print(
                f"Direct {m['direct_files']} files ({m['direct_bytes']} B), upload inputs {m['staged_bytes']} B · missing {m['missing']} · conflicts {m['conflicts']}"
            )
        for w in out["warnings"][:6]:
            print("Warning:", w, file=sys.stderr)
        return
    if a.cmd == "history" and all("ref" in r for r in out):
        for r in out:
            print(r["ref"], r["state"], r["project"], r.get("node", ""))
        return
    if a.cmd == "jobs":
        for r in out:
            print("#{id:<5} {state:<14} {target:<17} {project} {cards}".format(**r))
        if not out:
            print("No jobs")
        return
    if isinstance(out, dict) and "state" in out:
        print(
            "#%s %s %s %s"
            % (out["id"], out["state"], out.get("target", ""), out.get("note", out.get("path", "")))
        )
        if out.get("workspace") and out["state"] not in DONE:
            print(out["workspace"])
        if out.get("next"):
            print(out["next"])
        if a.cmd == "show" and out.get("stats"):
            metrics = out["stats"]
            print(
                "upload %d B · reused %d B · return %d B"
                % (
                    metrics.get("push_bytes", 0),
                    metrics.get("cache_saved", 0),
                    metrics.get("pull_bytes", 0),
                )
            )
        launch = (out.get("ended") or {}).get("start") or out.get("launch")
        if a.cmd == "show" and launch and launch.get("command"):
            print(out["node"], launch["cards"], shlex.join(launch["command"]))
        if a.cmd == "show" and out.get("ended"):
            end = out["ended"]
            print("exit", end["exit_code"], "· port", (end.get("start") or {}).get("port"))
        return
    print(json.dumps(out, indent=2, ensure_ascii=False))


def main():
    raw = sys.argv[1:]
    if not raw:
        print(
            f"{PROGRAM} {VERSION} · {PROGRAM} init → {PROGRAM} config → {PROGRAM} run SCRIPT --on SSH_ALIAS:cpu --wait\n{PROGRAM} status | jobs | logs ID | result ID | --help"
        )
        return 0
    cut = raw.index("--") if "--" in raw else len(raw)
    front, extra = raw[:cut], raw[cut + 1 :]
    js = "--json" in front
    try:
        try:
            a = parser().parse_args([s for s in front if s != "--json"])
        except SystemExit as e:
            if js and e.code:
                raise Problem("USAGE", "invalid arguments")
            raise
        a.json = js
        a.extra = extra
        need(not extra or a.cmd in ("plan", "run"), "unexpected trailing command")
        out = run_cli(a)
        if out is None:
            return 0
        if a.cmd == "run" and a.wait and not a.dry_run:
            if not js:
                display(a, out)
                display_logs(out["id"], 40, True, False)
            out = detail(wait_for(out["id"])["id"])
        display(a, out)
        if a.cmd in ("doctor", "status") and any("error" in n for n in out["nodes"]):
            return 4
        if a.cmd in ("collect", "wait") or a.cmd == "run" and a.wait and not a.dry_run:
            if out["state"] != "success":
                rc = (out.get("ended") or {}).get("exit_code")
                if a.cmd == "run" and rc:
                    return rc if rc > 0 else 128 - rc
                return 5
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        code = getattr(e, "code", "INVALID")
        if isinstance(e, KeyError):
            message = "unknown name or missing field " + str(e)
        else:
            message = str(e)
        action = (
            PROGRAM
            + " "
            + {
                "CONFIG": "init",
                "ENV": "env list",
                "DEPENDENCY": "env inspect",
                "SOURCE_ENV": "env inspect",
                "PORTABILITY": "env inspect",
                "DOCKER": "env inspect",
                "BUDGET": "map list",
                "VIEW": "map list",
                "LOCK": "env inspect",
                "MISSING": "--help",
                "BUILD": "env cache",
            }.get(code, "")
            if code
            in (
                "CONFIG",
                "ENV",
                "DEPENDENCY",
                "SOURCE_ENV",
                "PORTABILITY",
                "DOCKER",
                "BUDGET",
                "VIEW",
                "LOCK",
                "MISSING",
                "BUILD",
            )
            else hint(code)
        )
        if any(arg == "config" for arg in front[:2]):
            message = "".join(ch if ch.isprintable() else " " for ch in message)
            action = PROGRAM + " config --help"
        action = getattr(e, "next", action)
        if js:
            print(
                json.dumps(
                    dict(
                        schema=1,
                        data=getattr(e, "details", {}),
                        version=VERSION,
                        ok=False,
                        error=dict(code=code, message=message, next=action),
                    ),
                    ensure_ascii=False,
                )
            )
        else:
            for row in getattr(e, "details", {}).get("candidates", [])[:12]:
                print(row.get("path", ""), row.get("reason", ""), file=sys.stderr)
            print("E_" + code + " " + message + "  →  " + action, file=sys.stderr)
        return 4 if code in ("LINK", "NODE") else 3 if code in ("BUSY", "SPACE") else 2


if __name__ == "__main__":
    sys.exit(main())
