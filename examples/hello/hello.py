import json
import os
import socket
from pathlib import Path

out = Path(os.environ["GPUJOB_OUTPUT"])
result = dict(
    message="Hello GPUJob",
    host=socket.gethostname(),
    gpus=int(os.environ["GPUJOB_NGPUS"]),
    port=int(os.environ["MASTER_PORT"]),
)
print(result, flush=True)
(out / "metrics.json").write_text(json.dumps(result))
