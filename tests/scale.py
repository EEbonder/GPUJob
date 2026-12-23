"""Synthetic planning load. No actual large files, devices, disk allocation or SSH."""
from pathlib import Path
import json, sys, tempfile, time, resource
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/gpujob"))
import mappings

start = time.monotonic()
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    path = root / "manifest.txt"
    count = 60000
    with path.open("w") as f:
        for i in range(4 * count):
            f.write("image-%06d.jpg\n" % (i % count))
    manifest = {}
    for p, r in mappings.lines(path, root):
        manifest[str(p)] = dict(name="data", kind="data", content=[2**21, "a" * 64])
    route = dict(
        inputs=manifest,
        local="home",
        maps=dict(data=dict(home=dict(path=str(root)), peer=dict(path="/mapped"))),
        hard={},
        aliases={},
        configs={},
        limits={"data": 0},
    )
    spec = dict(argv=[], env={})
    calls = []

    def response(node, op, **kw):
        calls.append(len(kw["items"]))
        return dict.fromkeys(kw["items"], "hit")

    with patch.object(mappings.c, "rpc", side_effect=response):
        sources = mappings.resolve(dict(routing=route), dict(name="peer"), spec)
    info = spec["transfer_plan"]
    assert len(manifest) == count and info["direct_bytes"] == count * 2**21
    assert info["staged_bytes"] == 0 and not sources and max(calls) <= 2048
    print(
        json.dumps(
            dict(
                simulated=True,
                refs=count * 4,
                unique=count,
                logical_bytes=info["direct_bytes"],
                batches=len(calls),
                manifest_disk_bytes=path.stat().st_blocks * 512,
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                seconds=time.monotonic() - start,
            )
        )
    )
