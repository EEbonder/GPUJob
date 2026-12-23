"""Existing environment resolution. Only the submission client can save a choice."""
import time
from pathlib import Path as P
import config as c
import envscan as scan
import requirements as req
from worker import digest, read, safe, write, need, Problem, lock


def record_probe(node, ctx):
    target = ctx["target"]
    path = c.CFG / "discovery" / (digest([node["volume"], target["exe"]]) + ".json")
    path.parent.mkdir(exist_ok=True)
    write(
        path,
        dict(
            identity=target["identity"],
            verified_at=ctx["verified_at"],
            fingerprint=target["fingerprint"],
            python=target["python"],
        ),
    )


def inventory(node, **kwargs):
    obj = catalog(node, **kwargs)
    for item in obj["items"]:
        path = c.CFG / "discovery" / (digest([node["volume"], item["path"]]) + ".json")
        if item["trusted"] and path.is_file():
            try:
                last = read(safe(path))
                if last.get("identity") == item["identity"]:
                    item["last_probe"] = last
            except (OSError, ValueError, KeyError):
                pass
    return obj


def catalog(node, keys=(), refresh=False, persist=False):
    name = node["name"]
    roots = c.registry("env-roots").get(name, {}).get("paths", [])
    registered = sorted({x[name] for x in c.registry("env").values() if name in x})
    keys = sorted(set(keys) | set(scan.FRAMEWORKS))
    token = digest([node["volume"], roots, registered, keys])
    path = c.CFG / "discovery" / (name + ".json")
    if not refresh and path.is_file():
        try:
            obj = read(safe(path))
            if obj["key"] == token and 0 <= time.time() - obj["at"] < 300:
                return dict(obj, cached=True)
        except (OSError, KeyError, ValueError):
            pass
    obj = c.rpc(node, "env_catalog", roots=roots, registered=registered, keys=keys)
    obj.update(key=token, node=name, at=time.time(), cached=False)
    if persist:
        path.parent.mkdir(exist_ok=True)
        write(path, obj)
    return obj


def error(code, msg, f, n, items, **more):
    exc = Problem(code, msg)
    exc.details = dict(
        node=n["name"],
        source=f["source"],
        requested=f.get("requested"),
        mode=f["mode"],
        ready=False,
        requires_choice=code in ("ENV_AMBIGUOUS", "ENV_DEPENDENCY_MISSING", "ENV_NOT_FOUND"),
        candidates=items,
        requirements=f["contract"]["needs"],
        limitations=more.pop("limitations", f["contract"]["notes"]),
        **more,
    )
    exc.next = c.PROGRAM + " env refresh " + n["name"]
    raise exc


def memory_file(f, n, entry):
    return c.CFG / "choices" / (digest([f["root"], n["name"], entry]) + ".json")


def priority(f, n):
    key = n["name"]
    requested = f["requested"]
    if requested:
        return requested, f["origin"], None
    if f["mode"] != "mapped":
        for entry in dict.fromkeys([f["entry"], "*"]):
            path = memory_file(f, n, entry)
            if path.is_file():
                return read(safe(path))["path"], "remembered", read(safe(path))
    local = c.settings()["local"]
    if f["origin"] != "default":
        if key == local:
            return f["source"]["exe"], "active", None
        hits = sorted(
            {
                v[key]
                for v in f["aliases"].values()
                if key in v and v.get(local) == f["source"]["exe"]
            }
        )
        if len(hits) == 1:
            return hits[0], "mapping", None
        if hits:
            error(
                "ENV_AMBIGUOUS",
                "multiple mappings for " + key + ": " + ", ".join(hits),
                f,
                n,
                [dict(path=p, reason="mapping", trusted=True) for p in hits],
            )
    if f["mode"] == "mapped":
        error("ENV_NOT_FOUND", "no mapping on " + key, f, n, [])
    return None, "auto", None


def choose(n, f):
    key = n["name"]
    request, reason, record = priority(f, n)
    if record:
        if record["entry"] == "*" and record["keys"] != f["contract"]["keys"]:
            src = scan.probe(f["source"]["exe"], record["keys"])
            target = c.rpc(
                n, "env_probe", python=record["path"], keys=record["keys"], authorized=True
            )
            if (
                src["fingerprint"] != record["source"]
                or target["fingerprint"] != record["target"]
                or record["node_id"] != digest(n["volume"])
                or record["contract"] != f["project_hash"]
            ):
                error("ENV_CHANGED", "saved project choice stale", f, n, [])
            return record["path"], reason, None, [], True
        if (
            record["node_id"] != digest(n["volume"])
            or record["source"] != f["source"]["fingerprint"]
            or record["contract"] != f["project_hash" if record["entry"] == "*" else "entry_hash"]
        ):
            error(
                "ENV_CHANGED",
                "saved choice stale; review with env match and explicitly remember or forget",
                f,
                n,
                [],
            )
    if request == "system":
        return scan.SYSTEM, reason, record, [], True
    if request and request.startswith("/"):
        return request, reason, record, [], True
    if request and request.startswith("alias:"):
        alias = request[6:]
        if key not in f["aliases"].get(alias, {}):
            error("ENV_NOT_FOUND", "alias missing on " + key, f, n, [])
        return f["aliases"][alias][key], reason + " alias", record, [], True
    if (
        not request
        and f["origin"] == "default"
        and not f["contract"]["needs"]
        and not f["contract"]["notes"]
    ):
        return scan.SYSTEM, "standard library", None, [], True
    rows = catalog(n, f["contract"]["keys"], refresh=True)["items"]
    if request:
        name = request.removeprefix("name:")
        candidates = {r["path"]: r for r in rows if r["name"] == name}
        if not request.startswith("name:") and request in f["aliases"]:
            path = f["aliases"][request].get(key)
            if not path:
                error("ENV_NOT_FOUND", "alias " + request + " has no entry on " + key, f, n, rows)
            candidates.setdefault(path, dict(path=path, origin="registered", trusted=True))
        if not candidates:
            error("ENV_NOT_FOUND", "unknown environment " + request + " on " + key, f, n, rows)
        if len(candidates) > 1:
            error(
                "ENV_AMBIGUOUS",
                "select --env /absolute/path from " + ", ".join(candidates),
                f,
                n,
                list(candidates.values()),
            )
        p, row = next(iter(candidates.items()))
        if not row["trusted"]:
            error(row["status"], row.get("reason", "untrusted environment"), f, n, [row])
        return (
            p,
            reason + " " + row["origin"],
            record,
            [row],
            row["origin"] in ("registered", "root", "managed", "system"),
        )
    contract = f["contract"]
    needs = contract["needs"]
    wanted = set(needs) - {"python"}
    if not wanted and f["origin"] != "default":
        wanted = {k for k in scan.FRAMEWORKS if k in f["source"]["packages"]}
    qualified = []
    for r in rows:
        versions = r.get("packages", {})
        r["missing"] = sorted(wanted - set(versions))
        r["mismatch"] = [
            k for k, v in needs.items() if k in versions and req.satisfies(versions[k], v) is False
        ]
        if (
            needs.get("python")
            and r.get("python_hint")
            and req.satisfies(r["python_hint"], needs["python"]) is False
        ):
            r["mismatch"].append("python")
        if not r["trusted"] or r["missing"] or r["mismatch"]:
            continue
        if not wanted and not needs:
            continue
        drift = [
            k
            for k in wanted
            if f["source"]["packages"].get(k) not in (None, versions[k]) and not needs.get(k)
        ]
        r["differences"] = drift
        if drift or contract["notes"]:
            continue
        r["reason"] = "matches known direct dependencies"
        qualified.append(r)
    cached = [x for x in qualified if x["kind"] == "cache"]
    pool = cached or qualified
    if len(pool) != 1:
        available = any(r.get("trusted") and not r.get("missing") for r in rows)
        code = "ENV_AMBIGUOUS" if available else "ENV_DEPENDENCY_MISSING"
        error(
            code,
            "select an existing environment on "
            + key
            + " with --env NAME or --env /absolute/python",
            f,
            n,
            rows,
        )
    item = pool[0]
    return (
        item["path"],
        "verified cache" if cached else "discovered",
        None,
        [item],
        item["origin"] in ("registered", "root", "managed", "system"),
    )


def native(n, f):
    key = n["name"]
    contract = f["contract"]
    src = f["source"]
    bound = f.get("bound")
    if bound is not None:
        if key not in bound or bound[key]["node"] != digest(n["volume"]):
            error("ENV_CHANGED", "node identity changed", f, n, [])
        fixed = bound[key]
        path, reason, record, items, authorized = (
            fixed["path"],
            fixed["reason"],
            None,
            [],
            fixed["authorized"],
        )
    else:
        path, reason, record, items, authorized = choose(n, f)
    keys = contract["keys"]
    cache_dir = P(n["volume"]["work"]) / "managed-envs"
    cache_key = None
    try:
        if cache_dir in P(path).parents:
            cache_key = P(path).parent.parent.name
            need(
                P(path) == cache_dir / cache_key / "bin/python", "invalid cached path", "ENV_BROKEN"
            )
            c.rpc(n, "env_native_cache", key=cache_key)
        x = c.rpc(n, "env_probe", python=path, keys=keys, authorized=authorized)
    except Problem as exc:
        if exc.code in ("LINK", "MOUNT", "IDENTITY", "NODE"):
            raise
        error(
            "ENV_CHANGED" if record or bound else exc.code,
            str(exc),
            f,
            n,
            items or [dict(path=path)],
        )
    if (record and record["target"] != x["fingerprint"]) or (
        bound and fixed["fingerprint"] != x["fingerprint"]
    ):
        error("ENV_CHANGED", "selected interpreter or key dependency changed: " + path, f, n, items)
    result = req.assess(src, x, contract, f["strict"])
    missing = result["missing"]
    must = set(contract["explicit"])
    if f["strict"] or reason == "discovered":
        must.update(contract["needs"])
    bad = None
    if set(missing) & must:
        bad = "ENV_DEPENDENCY_MISSING"
    elif f["strict"] and (result["unknown"] or result["limitations"]):
        bad = "ENV_CONSTRAINT"
    elif result["strict_diff"] or (
        (f["strict"] or reason == "discovered") and result["dependency_diff"]
    ):
        bad = "ENV_VERSION_MISMATCH"
    launch = contract["launcher"]
    if launch in ("accelerate", "deepspeed") and launch not in x["launchers"]:
        bad = "ENV_RUNTIME_UNAVAILABLE"
    if bad and not f.get("compare"):
        error(
            bad,
            "check "
            + path
            + ": "
            + str(missing or result["dependency_diff"] or result["strict_diff"] or launch),
            f,
            n,
            items,
            target=x,
            **result,
        )
    return dict(
        result,
        source=src,
        target=x,
        origin=reason,
        mode=f["mode"],
        requested=f["requested"],
        method="cache"
        if cache_key
        else "mapped"
        if "alias" in reason or "mapping" in reason or "registered" in reason
        else "native",
        python=path,
        fingerprint=x["fingerprint"],
        verified_at=time.time(),
        probe_keys=keys,
        authorized=authorized,
        ready=not bad,
        requires_choice=False,
        strict=f["strict"],
        cache_key=cache_key,
        cache_hit=bool(cache_key),
        candidates=items,
        upload_bytes=0,
        download_bytes=0,
        peak=0,
        changes_existing=False,
        network=False,
    )


def remember(n, f, ctx, scope, expected=None):
    entry = f["entry"] if scope == "entry" else "*"
    need(ctx.get("probe_keys") and ctx["ready"], "remember an existing interpreter only", "ENV")
    rec = dict(
        keys=f["contract"]["keys"],
        root=f["root"],
        entry=entry,
        node=n["name"],
        node_id=digest(n["volume"]),
        source=f["source"]["fingerprint"],
        source_exe=f["source"]["exe"],
        target=ctx["fingerprint"],
        contract=f["project_hash" if entry == "*" else "entry_hash"],
        path=ctx["python"],
    )
    path = memory_file(f, n, entry)
    with lock(c.CFG / "env.lock", True):
        if expected is not None:
            need(
                (read(safe(path)) if path.exists() else {}) == expected,
                "choice changed",
                "CONFLICT",
            )
        path.parent.mkdir(exist_ok=True)
        write(path, rec)
    return rec


def menu(a, failure):
    x = failure.details
    rows = [r for r in x["candidates"] if r.get("trusted") and r.get("path")]
    print(
        "Node",
        x["node"],
        "· local",
        x["source"]["exe"],
        x["source"]["python"],
        x["source"]["packages"].get("torch", ""),
    )
    for i, r in enumerate(rows, 1):
        print(
            f"[{i}]",
            r["path"],
            r.get("python_hint", ""),
            r.get("packages", {}).get("torch", ""),
            r.get("reason", ""),
            "missing",
            ",".join(r.get("missing", [])[:6]),
            "differences",
            ",".join(r.get("differences", []) + r.get("mismatch", [])),
        )
    print("[p] absolute interpreter path   [0] cancel")
    print("Prepare separately after review: gpujob env sync " + x["node"] + " --env-mode rebuild")
    while True:
        try:
            v = input("Select environment: ").strip()
            if not v or v == "0":
                raise Problem("CANCELLED", "cancelled before submission")
            if v == "p":
                path = input("Absolute Python path: ").strip()
            elif v.isdecimal() and 0 < int(v) <= len(rows):
                path = rows[int(v) - 1]["path"]
            else:
                continue
            if not path.startswith("/"):
                continue
            scope = (
                input(
                    "[1] once  [2] remember entry  [3] remember project  [4] save alias  [b] back  [0] cancel: "
                ).strip()
                or "1"
            )
            if scope == "0":
                raise Problem("CANCELLED", "cancelled before submission")
            if scope == "4":
                a.save_alias = c.name(input("New mapping name: ").strip())
                scope = "1"
            if scope not in ("1", "2", "3"):
                continue
            a.menu_selected = True
            a.env = path
            a.remember = {"1": None, "2": "entry", "3": "project"}[scope]
            a.picked_node = x["node"]
            return
        except EOFError:
            raise Problem("CANCELLED", "no selection; nothing submitted")
