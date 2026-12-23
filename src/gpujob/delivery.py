"""Publish to the source project. Keep only a receipt and logs in managed storage."""
import ctypes
import errno
import os
from pathlib import Path as P
from config import transfer
from worker import (
    need,
    safe,
    rel,
    read,
    write,
    stamp,
    verify,
    check_mount,
    capacity,
    flushdir,
    declared,
)


def publish_file(src, dst, expected):
    """Linux RENAME_NOREPLACE. Never truncate, replace or link an existing result."""
    libc = ctypes.CDLL(None, use_errno=True)
    need(
        hasattr(libc, "renameat2"),
        "renameat2 unavailable, workspace retained",
        "TRANSFER_UNSUPPORTED",
    )
    if libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1):
        code = ctypes.get_errno()
        if code != errno.EEXIST:
            raise OSError(code, os.strerror(code), str(dst))
        need(stamp(dst) == expected, "output appeared: " + str(dst), "CONFLICT")
        src.unlink()
    flushdir(dst.parent)


def locate(dest, key, info):
    return safe(info["paths"][key]) if key in info["paths"] else safe(dest / rel(key))


def check(dest, z):
    need(read(safe(dest / "receipt.json")) == z, "receipt mismatch", "CHECKSUM")
    info = read(safe(dest / "delivery.json"))
    for k, v in z["files"].items():
        need(stamp(locate(dest, k, info)) == v, "changed result " + k, "CHECKSUM")
    return info


def live_base(p):
    dst = p["destinations"][p["outputs"][0]]
    out = safe(dst["path"])
    check_mount(out, dst["mount"])
    return safe(out.parent / ".gpujob-live" / p["id"])


def deliver(a, n, p, r, z, tmp):
    source = safe(a["origin"])
    check_mount(source, p["source_mount"])
    need(source.is_dir(), "project missing", "MOUNT")
    paths = {}
    targets = {}
    meta = {}
    groups = {}
    checked = set()
    for k, val in z["files"].items():
        if not k.startswith("files/"):
            meta[k] = val
            continue
        path = rel(k[6:])
        key = next((x for x in p["outputs"] if declared(path, [x])), None)
        if key:
            target = p["destinations"][key]
            base = safe(target["path"])
            if base not in checked:
                check_mount(base, target["mount"])
                checked.add(base)
            dst = safe(base / P(path).relative_to(key))
        else:
            need(not any(part.startswith(".") for part in P(path).parts), "unsafe extra output")
            dst = safe(source / path)
            base = source
        paths[k] = str(dst)
        need(dst not in targets, "overlapping return paths", "CONFLICT")
        targets[dst] = val
        if p.get("direct"):
            need(stamp(dst) == val, "local result changed", "CHECKSUM")
        elif dst.exists():
            need(
                dst.is_file() and stamp(dst) == val,
                "output exists: " + str(dst) + ". Move the old file then recover " + str(a["id"]),
                "CONFLICT",
            )
        else:
            groups.setdefault(base, {})[k] = val
    amount = 0
    for base, parts in groups.items():
        base.mkdir(parents=True, exist_ok=True)
        stage = safe(base / (".gpujob-partial-" + a["uuid"]))
        stage.mkdir(mode=0o700, exist_ok=True)
        capacity(stage, sum(v[0] for v in parts.values()), p["reserve"])
        transfer(n, r, stage, list(parts), False)
        verify(stage, parts)
        for k, v in parts.items():
            src = safe(stage / rel(k))
            dst = safe(paths[k])
            dst.parent.mkdir(parents=True, exist_ok=True)
            with src.open("rb") as f:
                os.fsync(f.fileno())
            publish_file(src, safe(dst), v)
            amount += v[0]
        for folder in sorted(stage.rglob("*"), reverse=True):
            if folder.is_dir() and not folder.is_symlink():
                folder.rmdir()
        stage.rmdir()
    tx = transfer(n, r, tmp, list(meta), False)
    verify(tmp, meta)
    for k in meta:
        with (tmp / k).open("rb") as f:
            os.fsync(f.fileno())
        flushdir((tmp / k).parent)
    output = p["destinations"][p["outputs"][0]]["path"]
    info = dict(output=output, paths=paths, outputs=[v["path"] for v in p["destinations"].values()])
    write(tmp / "delivery.json", info)
    return tx, (amount + sum(v[0] for v in meta.values()) if n["ssh"] else 0)
