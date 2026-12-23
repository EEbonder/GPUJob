"""Create a read-only query catalog for closed job snapshots without merging queues."""
import argparse, sqlite3, sys, tempfile, os, re
from pathlib import Path as P

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "src/gpujob"))
from worker import safe, need, read, write, digest, rel


def catalog(source, version, save):
    old = version == "v4"
    db = safe(source / ("ledger.sqlite" if old else "queue.db"))
    conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        need(conn.execute("pragma integrity_check").fetchone()[0] == "ok", "database integrity")
        for row in conn.execute("select * from jobs order by created"):
            j = dict(row)
            job = str(j["id"])
            ref = version + ":" + job
            need(j["state"] in ("success", "failed", "cancelled"), "drain before indexing: " + ref)
            uid = rel(job if old else j["uuid"])
            need(re.fullmatch("j[0-9a-f]+" if old else "[0-9a-f]+", uid), "invalid identity")
            snap = safe(source / ("snapshots" if old else "submissions") / uid)
            plan = snap / ("plan.json" if old else "plan")
            receipt = snap / ("receipt.json" if old else "receipt")
            table = "audit" if old else "events"
            events = [
                dict(x)
                for x in conn.execute(
                    "select * from " + table + " where id=? order by rowid", (j["id"],)
                )
            ]
            detail = dict(j, ref=ref, history=events)
            rec = version + "/records/" + uid + ".json"
            info = dict(
                ref=ref,
                project=j["project"],
                node=j["node"],
                state=j["state"],
                record=rec,
                created=j["created"],
            )
            if receipt.exists():
                z = read(safe(receipt))
                p = read(safe(plan))
                clean = read(safe(snap / ("clean.json" if old else "clean")))
                token = read(safe(snap / ("private.json" if old else "request")))["token"]
                fields = [uid, p["node"]] if old else [uid]
                need(
                    digest(fields + [token, z["files"], z["final"]])
                    == z["receipt"]
                    == clean["receipt"],
                    "receipt mismatch " + ref,
                )
                path = rel(j["project"]) + "/" + job if old else job + "-" + uid

                info.update(
                    archive=("" if version == "v51" else version + "/") + path,
                    log="logs/combined.log" if old else "logs/run.log",
                    output="outputs" if old else "files/" + rel(p["outputs"][0]),
                )
                detail.update(plan=p, receipt=z, clean=clean)
            else:
                need(j["state"] == "cancelled" and not plan.exists(), "missing receipt " + ref)
            out = save / rec
            out.parent.mkdir(parents=True, exist_ok=True)
            need(not out.exists(), "duplicate reference")
            write(out, detail)
            yield info
    finally:
        conn.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Index snapshots already copied into a new, inactive root."
    )
    parser.add_argument("--root", type=P, required=True)
    parser.add_argument("--versions", nargs="+", choices=["v4", "v50", "v51"], required=True)
    a = parser.parse_args()
    root = safe(a.root)
    work = safe(root / "runtime")
    target = safe(root / "config/archive-index.json")
    need(not target.exists(), "index already exists")
    rows = []
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for v in a.versions:
            folder = safe(work / "history" / v)
            need(not (folder / "records").exists(), "history exists")
            src = work if v == "v51" else folder
            rows.extend(catalog(src, v, P(tmp)))
        for row in rows:
            if row.get("archive"):
                dest = safe(work / "receipts" / rel(row["archive"]))
                receipt = read(P(tmp) / row["record"])["receipt"]
                need(receipt == read(safe(dest / "receipt.json")), "archive identity")
                import delivery

                delivery.check(dest, receipt)
        for v in a.versions:
            directory = work / "history" / v
            directory.mkdir(exist_ok=True, parents=True)
            if (P(tmp) / v / "records").exists():
                (P(tmp) / v / "records").rename(directory / "records")
        write(target, rows)
    print("archived records", len(rows))


if __name__ == "__main__":
    main()
