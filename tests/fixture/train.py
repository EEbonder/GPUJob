"""Synthetic only, no CUDA initialization."""
import json, os, sys, time, socket
from pathlib import Path

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
p = Path(os.environ["GPUJOB_OUTPUT"])
mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
if mode == "empty":
    print("intentionally empty", flush=True)
    sys.exit(0)
if mode == "outside":
    Path("unexpected.pt").write_bytes(b"important result")
if mode == "socket":
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(os.environ["TMPDIR"] + "/listener-test")
    sock.close()
if mode == "delay":
    (p / "checkpoint.pt").write_bytes(b"partial checkpoint")
    print("started", flush=True)
    time.sleep(24)
if mode == "fail":
    (p / "checkpoint.pt").write_bytes(b"recoverable checkpoint")
    print("exit 17 by design", flush=True)
    sys.exit(17)
model = Path("checkpoints/best.pt")
payload = dict(
    port=int(os.environ["MASTER_PORT"]),
    ngpus=int(os.environ["GPUJOB_NGPUS"]),
    args=sys.argv[1:],
    weights=model.read_text() if model.exists() else None,
    other=Path("checkpoints/other.pt").exists(),
    host=socket.gethostname(),
)
if os.getenv("DATA_ROOT"):
    payload["sample"] = (Path(os.environ["DATA_ROOT"]) / "sample.txt").read_text()
    payload["model"] = (Path(os.environ["MODEL_ROOT"]) / "weight.txt").read_text()
print(json.dumps(payload, ensure_ascii=False), flush=True)
(p / "metrics.json").write_text(json.dumps(payload, ensure_ascii=False))
