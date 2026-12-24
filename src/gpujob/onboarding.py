"""Three short decisions. Nothing is created when choosing a path."""
from types import SimpleNamespace as Args
import cluster
import config as c
import preferences as prefs
from terminal import Back, interact
from worker import Problem


def pick_root(ui, report, host=None, conf="", allow=False):
    from tui import fault

    t = ui.t
    while True:
        choices = report["choices"]

        def label(x):
            return (
                ("★ " if x["path"] == report["recommended"] else "")
                + x["path"]
                + (" · " + x["error"] if x["error"] else " · %.1f GiB" % (x["free"] / 2**30))
            )

        rows = [(i, label(x)) for i, x in enumerate(choices)] + [(None, t("manual"))]
        default = next(
            (i for i, x in enumerate(choices) if x["path"] == report["recommended"]), None
        )
        key = ui.choose(
            t("work"),
            rows,
            default=default,
            note=t("root_hint"),
            details=[report["account"] + "@" + report["host"], t("purpose")],
        )
        try:
            if key is None:
                path = ui.edit(t("absolute"), local=not host)
                if not path.startswith("/"):
                    ui.show(t("error"), t("absolute"))
                    continue
                report = cluster.workspace(host, conf, path, allow)
                obj = report["choices"][0]
            else:
                obj = choices[key]
            if "parent" not in obj:
                ui.show(t("error"), obj["path"], obj["error"])
                continue
            details = [
                t("parent") + "  " + obj["parent"],
                "→ " + obj["path"],
                t(
                    "disk",
                    obj["mount"][0],
                    obj["device"],
                    round(obj["free"] / 2**30, 2),
                    obj["used_percent"],
                ),
                t(
                    "access",
                    *[t("yes" if obj[k] else "no") for k in ("writable", "system", "existing")],
                ),
                t("quota") + "  " + (report["quota"] or t("unknown")),
            ]
            if obj["error"]:
                ui.show(t("blocked"), *details, obj["error"], t("why_" + obj["error"]))
                continue
            if (
                ui.choose(
                    t("work"),
                    [("ok", t("use")), ("back", t("back"))],
                    details=details,
                    note=t("purpose"),
                    help_text=t("root_hint"),
                )
                == "ok"
            ):
                return obj
        except Back:
            continue
        except (Problem, OSError) as e:
            fault(ui, e)


def local(ui, name="local", allow=False):
    from tui import confirm

    if not cluster.initialized():
        report = cluster.workspace(allow=allow)
        while True:
            choice = pick_root(ui, report, allow=allow)
            if confirm(ui, ui.t("init"), name, choice["path"], ui.t("purpose")):
                cluster.start_local(name, choice["path"], allow, choice["identity"])
                return


def ready(ui):
    from cli import inspect_nodes

    t = ui.t
    status = inspect_nodes(Args(node=None))
    lines = []
    for node in status["nodes"]:
        info = node.get("error") or t(
            "idle", sum(x["state"] == "idle" for x in node["devices"]), len(node["devices"])
        )
        lines.append(f'{node["name"]}  {info}  {c.nodes()[node["name"]]["volume"]["work"]}')
    lines.extend([c.PROGRAM + " config", c.PROGRAM + " plan train.py", c.PROGRAM + " run train.py"])
    return ui.choose(
        t("finish"),
        [("exit", t("exit")), ("configure", t("open_config")), ("more", t("more_hosts"))],
        details=lines,
        note=t("later"),
    )


def teach(a):
    from tui import add_server, items, setting, home, fault

    def run(ui):
        ui.lang = prefs.language(prefs.load().get("language", "auto"))
        stage = "resume" if cluster.initialized() else "welcome"
        while True:
            t = ui.t
            try:
                if stage == "resume":
                    k = ui.choose(
                        t("resume"),
                        items(ui, "overview", "complete", "tour", "language", "exit"),
                        details=[c.local()["volume"]["work"], t("fixed")],
                    )
                    if k == "language":
                        setting(ui, "language", False)
                    elif k == "exit":
                        return
                    else:
                        stage = dict(overview="summary", complete="peer", tour="welcome")[k]
                elif stage == "welcome":
                    k = ui.choose(
                        t("welcome"),
                        items(ui, "controller", "language", "exit"),
                        note=t("root_hint"),
                        details=[t("purpose")],
                    )
                    if k == "language":
                        setting(ui, "language", False)
                    elif k == "controller":
                        local(ui, a.name, a.allow_root_fs)
                        stage = "peer"
                    else:
                        return
                elif stage == "peer":
                    k = ui.choose(
                        t("step2"),
                        items(ui, "add_ssh", "skip", "back", "exit"),
                        details=[t("local") + "  " + str(c.work())],
                        note=t("trust"),
                    )
                    if k == "exit":
                        return
                    if k == "back":
                        stage = "welcome"
                        continue
                    if k == "add_ssh":
                        if not add_server(ui, a.ssh_config, a.allow_root_fs):
                            continue
                    stage = "summary"
                else:
                    k = ready(ui)
                    if k == "configure":
                        return home(ui, False)
                    if k == "exit":
                        return
                    stage = "peer"
            except Back:
                if stage in ("welcome", "resume"):
                    return
                stage = "peer" if stage == "summary" else "welcome"
            except (OSError, Problem) as e:
                fault(ui, e)

    interact(run)
