import os, json
from pathlib import Path

out = Path(os.environ["GPUJOB_OUTPUT"])
(out / "probe.json").write_text(
    json.dumps({"ngpus": os.environ["GPUJOB_NGPUS"], "rank": os.getenv("RANK")})
)
print("single process")
