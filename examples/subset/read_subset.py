"""Minimal adapter for exact subsets. It never enumerates a mapped root."""
import json
import os
from pathlib import Path

paths = json.loads(Path(os.environ["GPUJOB_PATHS"]).read_text())
summary = {"files": len(paths), "bytes": 0, "nonempty": 0}
for filename in paths.values():
    with Path(filename).open("rb") as stream:
        summary["nonempty"] += int(bool(stream.read(1)))
    summary["bytes"] += Path(filename).stat().st_size
print(summary)
(Path(os.environ["GPUJOB_OUTPUT"]) / "metrics.json").write_text(json.dumps(summary))
