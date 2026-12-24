"""Project editor. Keep drafts in memory. Submission belongs exclusively to the CLI."""
from pathlib import Path as P
import shlex
import secrets
import re

import config as c
import preferences as prefs
import profiles
from worker import Problem, need
from terminal import Back, interact
from tui import items, confirm, fault, environment, variables, add_mapping


def script(ui):
    files = profiles.scripts(P.cwd())
    rows = [(f, f) for f in files] + items(ui, "manual")
    result = ui.choose(ui.t("choose_script"), rows, search=len(files) > 6)
    return ui.edit(ui.t("file_hint")) if result == "manual" else result


def target(ui, values):
    from cli import inspect_nodes
    from types import SimpleNamespace

    t = ui.t
    nodes = c.nodes()
    rows = [(k, k + (" · " + t("local") if not x["ssh"] else "")) for k, x in sorted(nodes.items())]
    node = ui.choose(
        t("on"),
        rows + [(None, t("auto_host")), ("", t("ask"))],
        note=t("on_tip"),
        default=(values["on"] or "").partition(":")[0] or None,
    )
    if node == "":
        return "ask"
    if node is None:
        return "auto:" + (ui.edit(t("how_many")) or "1")
    info = inspect_nodes(SimpleNamespace(node=node))["nodes"][0]
    allowed = [v for v in info.get("devices", []) if v["state"] != "restricted"]
    details = [
        info.get("error")
        or "  ".join(str(x["index"]) + " " + t("gpu_" + x["state"]) for x in allowed)
    ]
    options = ["cpu"] + (["any_cards", "cards"] if allowed else [])
    k = ui.choose(
        node + " · " + t("devices"), items(ui, *options), details=details, note=t("snapshot")
    )
    if k == "cpu":
        return node + ":cpu"
    if k == "any_cards":
        value = ui.edit(t("how_many")) or "1"
        need(value.isdigit() and 0 < int(value) <= len(allowed), t("how_many"), "GPU")
        return node + ":auto:" + value
    value = ui.edit(t("which"))
    from project import targets

    cards = targets(node + ":" + value)[2]
    need(cards and set(cards) <= {x["index"] for x in allowed}, t("which"), "GPU")
    return node + ":" + value


def interpreter(ui, values):
    t = ui.t
    host = (values["on"] or "").split(":")[0]
    op = ui.choose(
        t("env"), items(ui, "keep_env", "named_env", "installed", "path"), note=t("env_tip")
    )
    if op == "keep_env":
        return None
    if op == "named_env":
        aliases = c.registry("env")
        names = [
            (k, k + "  " + v.get(host, ""))
            for k, v in aliases.items()
            if not host or host in ("auto", "ask") or host in v
        ]
        need(names, t("no_maps"), "ENV")
        return "alias:" + ui.choose(t("aliases"), names, search=len(names) > 6)
    if op == "path":
        path = ui.edit(t("path"))
        need(path.startswith("/"), t("path"), "ENV")
    else:
        need(host in c.nodes(), t("target_needed"), "NODE")
        rows = environment("list", host)["items"]
        choices = [(x["path"], x["name"] + "  " + x["path"]) for x in rows if x["trusted"]]
        need(choices, t("no_maps"), "ENV")
        path = ui.choose(t("installed"), choices, search=True)
    if host in c.nodes():
        result = environment("info", host, path)
        need(result["ready"], t("env_error"), "ENV")
    return path


def binding(ui, d, values):
    t = ui.t
    bound = dict(values["resources"])
    action = ui.choose(
        t("resources"),
        items(ui, "bind") + [(k, k + " = " + v) for k, v in bound.items()],
        note=t("resources_tip"),
        help_text=t("bound_help"),
    )
    if action == "bind":
        while True:
            rows = [(k, t("model") + "  " + k) for k in c.registry("resources")]
            rows += [("map:" + k, t("mapped_root") + "  " + k) for k in c.registry("maps")]
            source = ui.choose(
                t("bind"),
                rows + [(None, t("new_map"))],
                search=len(rows) > 7,
                note=t("resources_tip"),
                help_text=t("bound_help"),
            )
            if source is not None:
                break
            add_mapping(ui)
        mode = ui.choose(t("inject"), items(ui, "as_var", "as_flag"), note=t("resources_tip"))
        key = ui.edit(t("bind_key"))
        prefs.variable(key)
        need(key not in bound, t("conflict"), "CONFLICT")
        bound[key] = source
        changes = dict(resources=bound)
        if mode == "as_flag":
            flag = ui.edit(t("argflag"))
            need(re.fullmatch(r"--[\w-]+", flag), t("argflag"))
            changes["args"] = [*values["args"], flag, "{resource." + key + "}"]
    else:
        if not confirm(ui, t("unbind"), action, bound[action], t("retain"), remove=True):
            return
        del bound[action]
        changes = dict(resources=bound)
        args = values["args"][:]
        marker = "{resource." + action + "}"
        if marker in args:
            i = args.index(marker)
            del args[i - 1 if i and args[i - 1].startswith("--") else i : i + 1]
            changes["args"] = args
    profiles.update(d, changes)


def edit_field(ui, d, key, view):
    t = ui.t
    values = view["values"]
    if key == "resources":
        return binding(ui, d, values)
    if key == "on":
        value = target(ui, values)
    elif key == "env":
        value = interpreter(ui, values)
    elif key == "on_busy":
        value = ui.choose(
            t(key),
            items(ui, "queue", "fail") + [(None, t("inherit"))],
            default=values[key],
            note=t(key + "_tip"),
        )
    elif key == "launcher":
        value = ui.choose(
            t(key),
            [(k, k) for k in ("python", "bash", "torchrun", "argv")] + [(None, t("inherit"))],
            note=t("multi"),
        )
    elif key == "timeout":
        raw = ui.edit(t("duration"))
        value = profiles.seconds(raw) if raw else None
    else:
        raw = ui.edit(t(key) + " · " + t("list_tip"), secret=key == "args")
        value = shlex.split(raw) if raw.strip() else None
    if value is None:
        profiles.update(d, {}, [key])
    else:
        profiles.update(d, {key: value})


def display(t, key, value):
    if value is None:
        return t("inherit")
    if isinstance(value, dict):
        return ", ".join(f"{k}={v}" for k, v in value.items()) or "—"
    if isinstance(value, list):
        return shlex.join(value) or "—"
    if key == "on_busy" or value == "ask":
        return t(value)
    return str(value)


def report(ui, plan):
    t = ui.t
    estimate = plan["budget"].get("estimated_upload")
    return [
        plan["target"] + "  " + plan["node"] + "  " + shlex.join(plan["command"]),
        t("transfer")
        + "  "
        + (
            str(sum(estimate.values())) + " B"
            if estimate is not None and all(isinstance(x, int) for x in estimate.values())
            else t("unknown")
        ),
        t("outputs") + "  " + str(plan["outputs"]),
        *[
            key + " · " + t("content_ok" if info["state"] == "verified" else info["state"])
            for key, info in plan["bindings"].items()
        ],
        *plan["warnings"],
    ]


def lines(ui, view):
    t = ui.t
    data = view["values"]
    out = [t(k) + "  " + display(t, k, v) + " · " + t(view["sources"][k]) for k, v in data.items()]
    for k, v in view["bindings"].items():
        out.append(
            k + " · " + t("missing_state" if v["state"] == "missing" else "registered_state")
        )
    return out


def review(ui, d, request=None):
    from cli import plan_args

    t = ui.t
    view = profiles.preview(d)
    info = [
        str(d["root"]) + " · " + (d["entry"] or t("one")),
        t("private"),
        t("transfer") + " · " + t("unknown"),
    ]
    if request:
        info.append(shlex.join([request.entry, *request.extra]))
    info.extend(
        t(k) + "  " + display(t, k, a) + " → " + display(t, k, b)
        for k, (a, b) in view["diff"].items()
    )
    info.extend(lines(ui, view))
    keys = ["save", "check_plan", "edit", "cancel"]
    if not d["base_file"] and not d["current"] and d["changes"]:
        keys.append("export")
    while True:
        action = ui.choose(t("review"), items(ui, *keys), details=info, note=t("scope_note"))
        if action == "edit":
            return False
        if action == "cancel":
            return None
        if action == "check_plan":
            try:
                req = request or plan_args(
                    str((d["root"] / d["entry"]).relative_to(P.cwd())) if d["entry"] else script(ui)
                )
                plan = profiles.plan(d, req)
                summary = report(ui, plan)
                ui.show(t("plan_ok"), *summary)
                info[2] = summary[1]
            except (Problem, OSError, ValueError, KeyError) as exc:
                fault(ui, exc)
            continue
        if action == "export" and not confirm(ui, t("export"), str(d["root"] / "gpujob.toml")):
            continue
        profiles.save(d, action == "export")
        return True


def editor(ui, d, request=None):
    t = ui.t
    keys = profiles.FIELDS
    hints = {k: t(k + "_tip") for k in keys}
    help_text = {k: hint + " " + t("scope_note") for k, hint in hints.items()}
    help_text.update(resources=t("bound_help"), launcher=t("multi"), timeout=t("duration"))
    while True:
        view = profiles.preview(d)
        vals = view["values"]
        rows = [(k, t(k) + "   " + display(t, k, vals[k])) for k in keys]
        action = ui.choose(
            t("draft") + " · " + (d["entry"] or d["root"].name),
            items(ui, "review") + rows + items(ui, "vars", "cancel"),
            hints=dict(hints, vars=t("more_settings"), review=t("inspect_help")),
            help_text=help_text,
        )
        if action == "cancel":
            return False
        try:
            if action == "review":
                result = review(ui, d, request)
                if result is not False:
                    return result
            elif action == "vars":
                variables(ui, True)
            else:
                edit_field(ui, d, action, view)
        except Back:
            continue
        except (Problem, OSError, ValueError, KeyError) as exc:
            fault(ui, exc)
            if getattr(exc, "code", None) == "CONFLICT":
                return False


def project_page(ui):
    from cli import plan_args

    t = ui.t
    while True:
        d = profiles.draft()
        info = [
            str(d["root"]),
            d["base"].get("name", d["root"].name),
            str(d["base_file"] or t("no_file")),
            str(d["path"]) if d["current"] else t("private"),
        ]
        keys = (
            ["edit", "source_view", "scope_script", "check_plan", "restore"]
            if d["configured"]
            else ["guide", "edit", "scope_script", "skip_setup"]
        )
        key = ui.choose(t("here"), items(ui, *keys), details=info, note=t("help_here"))
        try:
            if key == "skip_setup":
                return
            if key == "guide":
                edit_field(ui, d, "on", profiles.preview(d))
            if key == "source_view":
                ui.show(t("active"), *info, *lines(ui, profiles.preview(d)))
                continue
            if key == "check_plan":
                ui.show(t("plan_ok"), *report(ui, profiles.plan(d, plan_args(script(ui)))))
                continue
            if key == "scope_script":
                d = profiles.draft(script(ui))
            if key == "restore":
                if not d["current"]:
                    ui.show(t("restore"), t("no_change"), t("private"))
                    continue
                if confirm(ui, t("restore"), str(d["path"]), t("retain"), remove=True):
                    d["changes"] = {}
                    profiles.save(d)
                    ui.show(t("removed"), str(d["root"]))
                continue
            if editor(ui, d):
                files = profiles.scripts(P.cwd())
                file = (
                    str((d["root"] / d["entry"]).relative_to(P.cwd()))
                    if d["entry"]
                    else "train.py"
                    if "train.py" in files
                    else next(iter(files), "SCRIPT")
                )
                ui.show(
                    t("saved"),
                    t("project_saved"),
                    *[shlex.join([c.PROGRAM, cmd, file]) for cmd in ("plan", "run")],
                )
                return
        except Back:
            continue
        except (Problem, OSError, ValueError, KeyError) as e:
            fault(ui, e)


def quick_setup(request):
    """Only called by an explicit interactive run. Fail closed on EOF/interrupt."""

    def session(ui):
        ui.lang = prefs.language(prefs.load().get("language", "auto"))
        t = ui.t
        if (
            ui.choose(
                t("quick"),
                items(ui, "guide", "later_run"),
                details=[request.entry],
                default="later_run",
            )
            != "guide"
        ):
            raise Problem("TARGET", t("target_needed"))
        d = profiles.draft()
        if request.on:
            view = profiles.preview(d)
            view["values"]["on"] = request.on
            edit_field(ui, d, "env", view)
        else:
            edit_field(ui, d, "on", profiles.preview(d))
        while editor(ui, d, request):
            d = profiles.draft()
            v = prefs.summary(True, request.entry)
            actual = v["values"]
            details = [
                t("on") + "  " + str(request.on or actual["on"]),
                t("env") + "  " + str(request.env or actual["env"] or t("auto")),
                t("launcher") + "  " + str(request.launcher or actual["launcher"]),
                t("outputs") + "  " + str(request.out or actual["outputs"]),
                t("on_busy")
                + "  "
                + str(request.busy or v["on_busy"])
                + "  "
                + str(v["timeout"])
                + " s",
                shlex.join([request.entry, *(actual["args"] or []), *request.extra]),
            ]
            step = ui.choose(
                t("continue_title"),
                items(ui, "continue_run", "only_save", "return_edit"),
                default="only_save",
                details=details,
                note=t("only_help"),
            )
            if step == "return_edit":
                continue
            if step == "continue_run":
                request.key = request.key or secrets.token_hex(12)
                return d["revision"]
            return False

    need(
        not profiles.is_private(" ".join([request.entry, *request.extra]))
        and not profiles.is_private(request.key or ""),
        "private request rejected",
        "VARIABLE",
    )
    result = interact(session)
    if result:
        print(c.PROGRAM + " jobs --key " + shlex.quote(request.key), flush=True)
    elif result is False:
        print(ui_message("saved_only"))
    return result


def ui_message(key):
    from messages import tr

    return tr(prefs.language(prefs.load().get("language", "auto")), key)
