"""Interactive configuration only. All mutations go through the controller API."""
from pathlib import Path as P
import time
from types import SimpleNamespace as Args
import cluster, mappings, environments, envscan
import config as c
import preferences as prefs
from terminal import Back, interact, pad
from worker import Problem, need, safe


def confirm(ui, title, *lines, remove=False):
    key = ui.choose(
        title,
        [(k, ui.t(k)) for k in ("save", "edit", "cancel")],
        default="cancel" if remove else "save",
        details=lines,
    )
    if key == "cancel":
        raise Back
    return key == "save"


def label(ui, k, val):
    return ui.t(val) if k in ("on_busy", "language") else str(val)


def setting(ui, key, explicit):
    t = ui.t
    old = prefs.summary(explicit)
    raw = old["user"]
    choices = {
        "language": ("auto", "zh-CN", "en"),
        "on_busy": ("queue", "fail"),
        "timeout": ("edit",),
    }
    rows = [(x, t(x)) for x in choices[key]] + [("reset", t("reset"))]
    selected = ui.choose(
        t(key),
        rows,
        default=raw.get(key, prefs.DEFAULTS[key]),
        details=[
            t("configured") + "  " + label(ui, key, raw.get(key, prefs.DEFAULTS[key])),
            t("active") + "  " + label(ui, key, old[key]) + " · " + t(old["sources"][key]),
        ],
        note=t("seconds") if key == "timeout" else t("user"),
    )
    if selected == "edit":
        selected = ui.edit(t("timeout") + " · " + t("seconds"))
    prefs.change(key, None if selected == "reset" else selected, explicit, expected=old)
    new = prefs.summary(explicit)
    ui.lang = new["locale"]
    ui.show(
        t("saved"),
        t("user")
        + " · "
        + t(key)
        + "  "
        + label(ui, key, new["user"].get(key, prefs.DEFAULTS[key])),
        t("active") + "  " + label(ui, key, new[key]) + " · " + t(new["sources"][key]),
    )


def defaults(ui, explicit):
    while True:
        v = prefs.summary(explicit)
        k = ui.choose(
            ui.t("prefs"),
            [
                (k, ui.t(k) + "    " + label(ui, k, v[k]) + " · " + ui.t(v["sources"][k]))
                for k in ("on_busy", "timeout")
            ],
        )
        try:
            setting(ui, k, explicit)
        except Back:
            pass


def variables(ui, explicit):
    t = ui.t
    choice(ui, explicit)
    explicit = True
    while True:
        v = prefs.summary(explicit)
        rows = [
            (
                k,
                k
                + " = "
                + (value if value is not None else "***")
                + " · "
                + t(v["var_sources"][k]),
            )
            for k, value in sorted(v["vars"].items())
        ]
        chosen = ui.choose(
            t("vars"),
            [(None, "+ " + t("add_var"))] + rows,
            details=[v["project"]],
            search=len(rows) > 7,
        )
        try:
            k = chosen or ui.edit(t("key"))
            prefs.variable(k)
            old = v["vars"].get(k)
            action = "edit"
            if chosen or k in v["vars"]:
                opts = ["edit"] + (["clear"] if k in v["overrides"] else [])
                action = ui.choose(
                    k,
                    [(a, t(a)) for a in opts],
                    details=[
                        t("current") + "  " + (old if old is not None else "***"),
                        v["project"],
                    ],
                )
            while True:
                val = None if action == "clear" else ui.edit(k + " · " + t("value"), secret=True)
                if val is not None:
                    prefs.variable(k, val)
                if confirm(
                    ui,
                    k,
                    v["project"],
                    t("current") + "  " + (old if old is not None else "—"),
                    t("new") + "  " + (t("clear") if val is None else val),
                    t("override_note"),
                    remove=val is None,
                ):
                    prefs.change("vars." + k, val, explicit, True, v)
                    ui.show(t("saved"), k + " · " + v["project"])
                    break
                if val is None:
                    break
        except Back:
            pass


def items(ui, *keys):
    return [(k, ui.t(k)) for k in keys]


def select_node(ui, remote=False):
    nodes = c.nodes()
    rows = [
        (k, k + ("  · " + ui.t("local") if not v["ssh"] else ""))
        for k, v in nodes.items()
        if not remote or v["ssh"]
    ]
    if not rows:
        ui.show(ui.t("servers"), ui.t("missing_node"))
        raise Back
    return ui.choose(ui.t("servers"), rows, search=len(rows) > 7)


def fault(ui, exc):
    code = getattr(exc, "code", "INVALID")
    note = {
        "VARIABLE": "variable_error",
        "CONFLICT": "conflict",
        "BUSY": "busy",
        "LINK": "link",
        "PROJECT": "no_project",
    }.get(code, "env_error" if code.startswith("ENV") else "invalid")
    detail = str(exc) if isinstance(exc, Problem) and not prefs.SECRET.search(str(exc)) else ""
    ui.show(ui.t("error"), ui.t(note), code, detail)


def add_server(ui, conf="", allow=False):
    from onboarding import pick_root, local

    t = ui.t
    local(ui, allow=allow)
    while True:
        hosts = cluster.aliases(conf)
        key = ui.choose(
            t("ssh"),
            [(None, t("manual")), ("", t("custom"))] + [(h, h) for h in hosts],
            search=len(hosts) > 5,
        )
        if key != "":
            break
        conf = str(P(ui.edit(t("sshfile"), local=True)).expanduser().absolute())
        safe(conf)
    host = key or ui.edit(t("ssh"))
    while True:
        if not confirm(ui, t("probe"), host, conf):
            host = ui.edit(t("ssh"), host)
            continue
        try:
            report = cluster.workspace(host, conf, allow=allow)
            identity = report["checked"]
            break
        except Problem as exc:
            fault(ui, exc)
            action = ui.choose(t("ssh"), items(ui, "retry", "edit", "back"), default="back")
            if action == "back":
                raise Back
            if action == "edit":
                host = ui.edit(t("ssh"), host)
            continue
    here = str(c.work())
    alias = host.split("@")[-1]
    while True:
        alias = ui.edit(t("alias"), alias)
        existing = c.registry("nodes").get(alias)
        if existing:
            there = existing["volume"]["work"]
            token = None
        else:
            choice = pick_root(ui, report, host, conf, allow)
            there, token = choice["path"], choice["identity"]
        if not confirm(
            ui,
            t("register"),
            identity["account"] + "@" + host + "  →  " + alias,
            t("local") + "  " + here,
            t("remote") + "  " + there,
            t("existing_root" if existing else "init"),
        ):
            continue
        args = Args(
            name=alias,
            ssh=host,
            ssh_config=conf,
            local_name="local",
            local_work=here,
            work=there,
            allow_root_fs=allow,
            identity=token,
            json=False,
            yes=True,
        )
        try:
            cluster.add(args, expected=identity)
        except Problem as exc:
            # Do not repeat a possibly successful initialization on a lost reply.
            if exc.code == "LINK":
                known = c.registry("nodes").get(alias)
                if known and known["ssh"] == host and known["volume"]["work"] == there:
                    c.rpc(known, "probe")
                    ui.show(t("registered_ok"), alias, there)
                    return True
                ui.show(t("link"), alias, there, c.PROGRAM + " servers")
                return
            fault(ui, exc)
            continue
        ui.show(t("registered_ok"), alias, there)
        return True


def servers(ui):
    t = ui.t
    while True:
        nodes = c.registry("nodes")
        rows = [(key, key + "  · " + (value["ssh"] or t("local"))) for key, value in nodes.items()]
        key = ui.choose(
            t("servers"),
            [(None, "+ " + t("add"))] + rows,
            note=t("registered_only"),
            search=len(rows) > 7,
        )
        try:
            if key is None:
                add_server(ui)
                continue
            n = nodes[key]
            actions = ["test"] + (["remove"] if n["ssh"] else [])
            action = ui.choose(
                key,
                items(ui, *actions),
                details=[n["ssh"] or t("local"), n["volume"]["work"], t("registered_only")],
            )
            if action == "test":
                c.rpc(n, "probe")
                ui.show(t("connected"), key, n["volume"]["work"])
            elif confirm(ui, t("remove"), key, n["volume"]["work"], t("retain"), remove=True):
                cluster.remove(key, expected=n)
                ui.show(t("removed"), key)
        except Back:
            pass


def add_mapping(ui):
    t = ui.t
    name = src = dest = ""
    while True:
        name = ui.edit(t("name"), name)
        src = ui.edit(t("input_root"), src, local=True)
        node = select_node(ui, True)
        dest = ui.edit(t("output_root"), dest)
        before = c.registry("maps").get(name, {})
        if not confirm(
            ui,
            t("maps") + "  " + name,
            c.settings()["local"] + "   " + src,
            node + "   " + dest,
            t("current") + "  " + before.get(node, {}).get("path", "—"),
            t("pending"),
            t("only_map"),
        ):
            continue
        try:
            mappings.add(name, src, [node + ":" + dest], expected=before)
        except (Problem, OSError) as exc:
            fault(ui, exc)
            continue
        ui.show(t("saved"), name, t("mapped"), t("only_map"))
        return


def resources(ui):
    t = ui.t
    local = c.settings()["local"]
    while True:
        maps = c.registry("maps")
        rows = [
            ((k, n), k + "  · " + n + "  " + v[local]["path"] + "  · " + t("unknown"))
            for k, v in maps.items()
            for n in v
            if n != local
        ]
        selected = ui.choose(
            t("maps"), [(None, "+ " + t("add"))] + rows, note=t("only_map"), search=len(rows) > 7
        )
        try:
            if selected is None:
                add_mapping(ui)
                continue
            name, node = selected
            m = maps[name]
            locations = [n + "   " + m[n]["path"] for n in (local, node)]
            action = ui.choose(
                name,
                items(ui, "paths", "sample", "manifest", "remove"),
                details=locations + [t("status") + "  " + t("unknown")],
            )
            args = Args(name=name, node=node, op="check", sample=None, manifest=None, expected=m)
            if action == "remove":
                if not confirm(ui, t(action), *locations, t("retain"), remove=True):
                    continue
                args.op = "remove"
                mappings.manage(args)
                ui.show(t("removed"), name, node)
                continue
            note = t("check_paths")
            if action == "sample":
                args.sample = int(ui.edit(t(action)))
                need(0 < args.sample <= 1000, t("sample"))
                note = t("scope_sample", args.sample)
            if action == "manifest":
                args.manifest = ui.edit(t(action), local=True)
                need(args.manifest, t(action))
                note = t("scope_manifest")
            if (
                ui.choose(
                    t("check"),
                    items(ui, "check", "cancel"),
                    details=[*locations, note, args.manifest or ""],
                )
                != "check"
            ):
                continue
            x = mappings.manage(args)
            ui.show(
                t(action),
                t("mapped") if action == "paths" else t("matches", x["matched"], x["count"]),
            )
        except Back:
            pass


def environment(op, node, target=None, entry=None, **kw):
    return environments.cli(
        Args(
            op=op,
            name=node,
            target=target,
            entry=entry,
            env=None,
            env_mode=None,
            budget=[],
            image=None,
            wheelhouse=None,
            strict_env=False,
            **kw,
        )
    )


def choice(ui, explicit, ask_entry=False):
    t = ui.t
    root = prefs.summary(explicit)["project"]
    if not root:
        root = prefs.summary(True)["project"]
        if (
            ui.choose(
                t("missing_project"),
                items(ui, "manual_root", "cancel"),
                default="cancel",
                details=[root, t("no_project")],
            )
            != "manual_root"
        ):
            raise Back
    entry = ui.edit(t("entry") + " · " + t("env_scope")) if ask_entry else None
    return root, entry or None


def edit_python(ui, node, record, explicit):
    t = ui.t
    path = record["path"]
    last = record.get("last_probe", {})
    when = (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(last["verified_at"]))
        if last
        else t("unknown")
    )
    info = [
        path,
        record.get("kind", "")
        + "   Python "
        + record.get("python_hint", "?")
        + "   PyTorch "
        + record.get("packages", {}).get("torch", "?"),
        t("last") + "  " + when,
        t("trusted") if record["trusted"] else t("untrusted") + "  " + record["status"],
    ]
    if not record["trusted"]:
        ui.show(t("details"), *info)
        return
    options = ["validate", "remember", "by_entry"]
    if node != c.settings()["local"]:
        options.append("save_env")
    action = ui.choose(node, items(ui, *options), details=info)
    if action == "validate":
        out = environment("info", node, path)
        v = out["target"]
        ui.show(
            t("verified"),
            path,
            "Python " + v["python"],
            "PyTorch " + v["packages"].get("torch", "?"),
            t("last") + "  " + time.strftime("%Y-%m-%d %H:%M:%S"),
        )
        return
    if action == "save_env":
        alias = src = ""
        while True:
            alias = ui.edit(t("name"), alias)
            existing = c.registry("env").get(alias, {})
            src = ui.edit(
                t("src"),
                src or existing.get(c.settings()["local"], environments.activation()[0]),
                local=True,
            )
            if confirm(
                ui,
                t(action) + "  " + alias,
                t("src") + "  " + src,
                node + "  " + path,
                t("current") + "  " + existing.get(node, "—"),
                t("user"),
            ):
                envscan.inspect_path(src, True)
                environments.save(alias, node + ":" + path, src, False, expected=existing)
                ui.show(t("saved"), alias, node, path)
                return
    root, _ = choice(ui, explicit)
    entry = None
    while True:
        if action == "by_entry":
            entry = ui.edit(t("entry"), entry or "")
            need(entry, t("entry"))
        before = environments.remembered(node, entry)
        out = environment("diff", node, path, entry)
        lines = [
            root + "  · " + (entry or t("one")),
            t("src") + "  " + out["source"]["exe"],
            node + "  " + path,
            t("current") + "  " + before.get("path", "—"),
            t("choice_note"),
        ]
        if out.get("missing"):
            lines.append(t("missing") + "  " + ", ".join(out["missing"]))
        if out.get("dependency_diff"):
            lines.append(t("diff") + "  " + str(out["dependency_diff"]))
        if confirm(ui, t(action), *lines):
            environment("remember", node, path, entry, expected=before)
            ui.show(t("saved"), node, root, entry or t("one"), path)
            return
        if not entry:
            return


def pythons(ui, explicit):
    t = ui.t
    node = select_node(ui)
    while True:
        action = ui.choose(
            t("python") + " · " + node, items(ui, "browse", "path", "aliases", "match", "forget")
        )
        try:
            if action == "aliases":
                mapped = c.registry("env")
                rows = [(k, k + "  " + v[node]) for k, v in mapped.items() if node in v]
                if not rows:
                    ui.show(t("aliases"), t("no_maps"))
                    continue
                alias = ui.choose(t("aliases"), rows, search=len(rows) > 7)
                pair = mapped[alias]
                op = ui.choose(
                    alias,
                    items(ui, "validate", "remove"),
                    details=[k + "  " + v for k, v in pair.items()],
                )
                if op == "validate":
                    x = environment("info", node, pair[node])
                    ui.show(t("verified"), pair[node], x["target"]["python"])
                elif confirm(ui, t("remove"), alias, node, pair[node], t("retain"), remove=True):
                    environment("unmap", alias, node, expected=pair)
                    ui.show(t("removed"), alias, node)
            elif action in ("match", "forget"):
                root, entry = choice(ui, explicit, True)
                saved = environments.remembered(node, entry)
                if action == "match":
                    out = environment("match", node, None, entry)
                    ui.show(
                        t("active"),
                        root,
                        entry or t("one"),
                        t("saved_path") + "  " + saved.get("path", "—"),
                        out["origin"],
                        out["python"],
                        out["level"],
                        t("missing") + "  " + ", ".join(out.get("missing", [])),
                    )
                elif not saved:
                    ui.show(t("forget"), t("none_choice"))
                elif confirm(
                    ui, t("forget"), node, root, entry or t("one"), saved["path"], remove=True
                ):
                    environment("forget", node, None, entry, expected=saved)
                    ui.show(t("removed"), root, node)
            elif action == "path":
                path = ui.edit(t("path"))
                need(path.startswith("/"), t("path"))
                out = environment("info", node, path)
                edit_python(
                    ui,
                    node,
                    dict(
                        out["target"],
                        trusted=True,
                        path=path,
                        python_hint=out["target"]["python"],
                        last_probe=out,
                    ),
                    explicit,
                )
            else:
                op = "list"
                while True:
                    data = environment(op, node)
                    rows = [(None, t("refresh"))] + [
                        (
                            x["path"],
                            x["name"]
                            + "  "
                            + x["kind"]
                            + "  "
                            + x.get("python_hint", "?")
                            + "  "
                            + x["path"],
                        )
                        for x in data["items"]
                    ]
                    path = ui.choose(
                        node + " · " + t("cache" if data["cached"] else "static"), rows, search=True
                    )
                    if path is None:
                        op = "refresh"
                        continue
                    edit_python(
                        ui, node, next(x for x in data["items"] if x["path"] == path), explicit
                    )
                    break
        except Back:
            pass


def home(ui, explicit):
    t = ui.t
    while True:
        current = prefs.summary(explicit)
        ui.lang = current["locale"]
        values = dict(
            language=t(current["language"]),
            servers=t("registered", len(current["nodes"])),
            here=current["project_name"] if current["project"] else t("missing_project"),
            python=t("mapped_count", len(current["environments"])),
            maps=t("registered", len(current["maps"])),
            vars=t("override_count", len(current["vars"]))
            if current["project"]
            else t("missing_project"),
            prefs=t(current["on_busy"]) + " · " + str(current["timeout"]) + " s",
        )
        rows = [(k, pad(t(k), 25) + value) for k, value in values.items()]
        key = ui.choose(
            "GPUJob " + c.VERSION + "   " + t("home"),
            rows,
            hints={k: t("help_" + k) for k in values},
        )
        try:
            if key == "language":
                setting(ui, key, explicit)
            elif key == "prefs":
                defaults(ui, explicit)
            elif key == "vars":
                variables(ui, explicit)
            elif key == "servers":
                servers(ui)
            elif not current["nodes"]:
                ui.show(t(key), t("missing_node"))
            elif key == "here":
                from project_menu import project_page

                project_page(ui)
            elif key == "python":
                pythons(ui, explicit)
            else:
                resources(ui)
        except Back:
            pass
        except (Problem, OSError, ValueError, KeyError) as exc:
            fault(ui, exc)


def run(explicit):
    interact(lambda ui: home(ui, explicit))
