"""One-way offline importer. Read only a consistent v4 backup. Never execute a project."""
import sys, sqlite3, argparse
from pathlib import Path as P

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "src/gpujob"))
import config as c
import worker as w


def build(args):
    old = P(args.config).resolve()
    registry = c.CFG
    stage = registry / "migration-draft"
    c.need(not stage.exists(), "migration draft already exists")
    stage.mkdir()
    machine = c.read(old / "machines.json")
    roots = c.read(old / "resources.json")
    nodes = c.nodes()
    local = c.settings()["local"]
    report = dict(projects=0, tasks=0, review=[], history=0)

    def store(group, key, value):
        out = stage / group / (c.name(key) + ".toml")
        if out.exists():
            c.need(c.toml(out) == value, "name conflict: " + key)
        else:
            c.save_toml(out, value)

    def content(data):
        key = c.digest(data)
        f = stage / "manifests" / key
        f.parent.mkdir(exist_ok=True)
        if not f.exists():
            c.write(f, data)
        return key

    def convert(entry, task, t, root):
        launcher = t["launcher"]
        argv = list(t.get("args", []))
        if launcher == "module":
            argv = ["{python}", "-m", t["entry"]] + argv
            launcher = "argv"
        elif launcher != "argv":
            argv = [t["entry"]] + argv
        opts = dict(
            command=argv,
            env=t["environment"],
            launcher=launcher,
            timeout=t.get("timeout", 0),
            outputs=["outputs"],
            required=["outputs/" + c.rel(k) for k in t.get("outputs", [])],
            vars=t.get("env", {}),
            reserve_gib=t.get("reserve_gib", machine["reserve_gib"]),
            peak_mib=(t.get("peak_bytes", 2**30) + 2**20 - 1) // 2**20,
            cwd=t.get("cwd", "."),
        )
        why = []
        for k in ("checkpoint_streams", "publish"):
            if t.get(k):
                opts[k] = t[k]
        for k in ("logs_only", "result_root", "private_inputs"):
            if t.get(k):
                why.append("verify " + k + " before enabling")
        if t.get("reviewed_paths"):
            opts[
                "migration_note"
            ] = "Legacy path review recorded. Check absolute paths and visible device numbering."
        if t.get("on_busy"):
            opts["on_busy"] = t["on_busy"]
        if t.get("requires"):
            opts["requires"] = t["requires"]
        if launcher in ("python", "torchrun", "bash"):
            opts["command"][0] = "{code}/" + c.rel(t["entry"])
        for alias, x in t.get("inputs", {}).items():
            c.name(alias)
            if x.get("policy") == "reuse":
                f = c.safe(P(x["manifest"]))
                if not f.is_file():
                    why.append("missing frozen manifest " + alias)
                    continue
                doc = c.read(f)
                c.need(
                    all(doc[k] == x.get(k, "") for k in ("resource", "version", "subpath")),
                    "manifest identity",
                )
                data = {c.rel(path): [None, h] for path, h in doc["sha256"].items()}
                v = content(data)
                key = c.name(x["resource"] + "-" + v[:12])
                env = "INPUT_" + alias.upper().replace("-", "_").replace(".", "_")
                locs = {}
                for n, b in roots[x["resource"]].items():
                    if n not in nodes:
                        continue
                    path = str(P(b) / x.get("subpath", ""))
                    location = (n, path)
                    if location not in loc_cache:
                        loc_cache[location] = c.rpc(nodes[n], "resource", path=path)
                    locs[n] = loc_cache[location]
                store("resources", key, dict(locations=locs, version=v))
                opts.setdefault("resources", {})[env] = key
                opts.setdefault("inputs", {})["manifest-" + alias] = dict(path=str(f))
                opts["command"] = [
                    arg.replace("{input." + alias + "}", "{resource." + env + "}").replace(
                        "{manifest." + alias + "}", "{input.manifest-" + alias + "}"
                    )
                    for arg in opts["command"]
                ]
            else:
                if "source_relative" in x:
                    path = root / c.rel(x["source_relative"])
                elif "path" in x:
                    path = P(x["path"])
                else:
                    # Bind explicitly scoped small subsets. Do not crawl a full dataset.
                    sub = x.get("subpath", "")
                    if not sub:
                        why.append("provide subset manifest for " + alias)
                        continue
                    path = c.safe(P(roots[x["resource"]][local]) / c.rel(sub))
                    base = path.parent if path.is_file() else path
                    data = {}
                    size = 0
                    for f in w.walk(path):
                        size += f.stat().st_size
                        if size > 4 * 2**20 or len(data) >= 256:
                            data = {}
                            break
                        data[str(f.relative_to(base))] = w.stamp(f)
                    if not data:
                        why.append("provide subset manifest for " + alias)
                        continue
                    v = content(data)
                    key = c.name(x["resource"] + "-" + v[:12])
                    env = "INPUT_" + alias.upper().replace("-", "_").replace(".", "_")
                    locs = {}
                    for n, b in roots[x["resource"]].items():
                        if n not in nodes:
                            continue
                        target = P(b) / sub
                        if path.is_file():
                            target = target.parent
                        locs[n] = c.rpc(nodes[n], "resource", path=str(target))
                        c.rpc(
                            nodes[n],
                            "validate",
                            resource=dict(locs[n], version=v, files=data),
                            strict=True,
                            save=False,
                        )
                    store("resources", key, dict(locations=locs, version=v))
                    opts.setdefault("resources", {})[env] = key
                    value = "{resource." + env + "}" + ("/" + path.name if path.is_file() else "")
                    opts["command"] = [
                        arg.replace("{input." + alias + "}", value) for arg in opts["command"]
                    ]
                    continue
                record = dict(path=str(path))
                if x.get("sha256"):
                    record["checksums"] = str(registry / "manifests" / content(x["sha256"]))
                if x.get("files") or x.get("manifest"):
                    why.append("explicit subset required " + alias)
                if not path.exists():
                    why.append("missing input " + alias)
                opts.setdefault("inputs", {})[alias] = record
        if why:
            opts["review"] = "; ".join(why)
            report["review"].append([entry, task, why])
        return opts

    loc_cache = {}
    c.need(
        set(nodes) == set(machine["nodes"]),
        "register matching aliases in the new installation first",
    )
    for name, old_node in machine["nodes"].items():
        current = nodes[name]
        c.need(
            current["volume"]["host"] == old_node["hostname"]
            and current["volume"]["uid"] == old_node["uid"],
            "registration mismatch",
        )
        c.need(current["volume"]["work"] != old_node["workspace"], "do not reuse old jobs")
    for name, env in c.read(old / "environments.json").items():
        if name == "system":
            continue
        if not all(isinstance(path, str) for path in env.values()):
            raise ValueError("review environment " + name)
        store("env", name, env)
    c.save_toml(stage / "original-mappings.toml", roots)
    for f in sorted((old / "projects").glob("*.json")):
        p = c.read(f)
        root = P(p["source"])
        tasks = {k: convert(p["name"], k, t, root) for k, t in p["tasks"].items()}
        store(
            "projects",
            p["name"],
            dict(name=p["name"], source=str(root), only=p["include"], tasks=tasks),
        )
        report["projects"] += 1
        report["tasks"] += len(tasks)
    with sqlite3.connect(
        P(args.ledger).resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT id,project,task,created,state,node,target FROM jobs ORDER BY created"
            )
        ]
        c.need(
            db.execute("pragma integrity_check").fetchone()[0] == "ok", "legacy ledger integrity"
        )
        for row in rows:
            p = P(machine["state"]) / "snapshots" / row["id"] / "plan.json"
            if p.is_file():
                row["result"] = c.read(p)["result"]
            c.need(
                row["state"] in ("success", "failed", "timeout", "cancelled"),
                "unresolved legacy job",
            )
    c.write(stage / "imported-history.json", rows)
    report["history"] = len(rows)
    c.write(stage / "report.json", report)
    print(
        "Draft:",
        stage,
        report["projects"],
        "profiles",
        report["tasks"],
        "tasks",
        len(report["review"]),
        "need review",
        report["history"],
        "records",
    )


def apply():
    src = c.CFG / "migration-draft"
    files = [
        p
        for p in src.rglob("*")
        if p.is_file() and p.name not in ["original-mappings.toml", "report.json"]
    ]
    c.need((src / "report.json").is_file() and files, "incomplete draft")
    for p in files:
        dest = c.safe(c.CFG / p.relative_to(src))
        c.need(not dest.exists() or dest.read_bytes() == p.read_bytes(), "conflict " + str(dest))
        if p.suffix == ".toml":
            c.toml(p)
    for p in files:
        dest = c.CFG / p.relative_to(src)
        if not dest.exists():
            w.copy(p, dest)
    print("Imported", len(files), "registry files. Historical results remain in place.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--config")
    p.add_argument("--ledger")
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if a.apply:
        apply()
    else:
        if not a.config or not a.ledger:
            p.error("provide --config and --ledger or --apply")
        build(a)
