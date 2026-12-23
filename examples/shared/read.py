from pathlib import Path
import json, os

x = (Path(os.environ["DATA_ROOT"]) / "sample.txt").read_text()
w = (Path(os.environ["MODEL_ROOT"]) / "weight.txt").read_text()
(Path(os.environ["GPUJOB_OUTPUT"]) / "metrics.json").write_text(json.dumps([x, w]))
print(x, w)
