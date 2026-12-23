"""Immutable history references. Never send an archived ID to the dispatcher."""
from pathlib import Path
from collections import deque
from config import CFG, work
from worker import copy, need, read, rel, safe, stamp
import delivery


def query(a):
    f = CFG / "archive-index.json"
    if not f.is_file():
        f = CFG / "imported-history.json"
    rows = read(f) if f.is_file() else []
    if a.cmd == "history":
        return rows
    need(
        a.cmd in ("show", "logs", "result", "wait", "collect"),
        "archived jobs are read-only",
        "HISTORY",
    )
    key = "v4:" + a.id if a.id.startswith("j") else a.id
    row = next((r for r in rows if r.get("ref") == key), None)
    need(row, "unknown archive reference, see history", "HISTORY")
    root = work()
    record = safe(root / "history" / rel(row["record"]))
    info = read(record)
    need(info["ref"] == key, "archive index mismatch", "CHECKSUM")
    if not row.get("archive"):
        need(a.cmd in ("show", "wait"), "job ended before execution, no archive", "HISTORY")
        return info
    dest = safe(root / "receipts" / rel(row["archive"]))
    receipt = read(safe(dest / "receipt.json"))
    need(receipt == info["receipt"], "archive receipt mismatch", "CHECKSUM")
    data = read(safe(dest / "delivery.json"))
    if a.cmd == "logs":
        path = safe(dest / rel(row["log"]))
        need(
            row["log"] in receipt["files"] and stamp(path) == receipt["files"][row["log"]],
            "archived log changed",
            "CHECKSUM",
        )
        with path.open(errors="replace") as h:
            lines = list(deque(h, maxlen=max(0, a.lines)))
        if a.json:
            return dict(ref=key, lines=lines)
        print("".join(lines), end="")
        return
    if a.cmd == "result":
        need(not a.last, "choose a reference or --last")
        path = safe(data["output"])
        need(path.exists() or a.json, "result moved: " + str(path), "MISSING")
        if a.to:
            out = safe(Path(a.to).absolute())
            need(not out.exists(), "export exists", "CONFLICT")
            delivery.check(dest, receipt)
            out.mkdir()
            for k, v in receipt["files"].items():
                target = out / rel(k)
                copy(delivery.locate(dest, k, data), target)
                need(stamp(target) == v, "invalid export", "CHECKSUM")
            path = out
        if a.path and not a.json:
            print(path)
            return
        return dict(
            id=key,
            state=row["state"],
            path=str(path),
            receipt_dir=str(dest),
            clean=bool(info.get("clean")),
        )
    if a.cmd == "collect":
        delivery.check(dest, receipt)
    return dict(info, archive=data["output"], receipt_dir=str(dest))
