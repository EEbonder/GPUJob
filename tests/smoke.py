"""Run on a configured controller. Uses only synthetic CPU jobs. No SSH setup changes."""
import argparse
import json
import subprocess
import tempfile
import shutil
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("node")
p.add_argument("--bin", default="gpujob")
args = p.parse_args()
target = args.node + ":cpu"


def run(*argv, code=0):
    proc = subprocess.run(
        [args.bin, "--json", *map(str, argv)], cwd=root, capture_output=True, text=True, timeout=180
    )
    if proc.returncode != code:
        raise RuntimeError(proc.stdout + proc.stderr)
    payload = json.loads(proc.stdout)
    assert payload["ok"] == (not code), payload
    return payload["data"]


def submit(*argv):
    return run("run", "train.py", "--on", target, *argv)["id"]


def verify(i):
    info = run("wait", i)
    assert (
        info["state"] == "success"
        and info["node"] == args.node
        and info["clean"]["state"] == "absent"
    )
    return Path(run("result", i)["path"])


with tempfile.TemporaryDirectory(prefix="gpujob-example-") as td:
    root = Path(td) / "project"
    root.mkdir()
    for f in ("train.py", ".gpujobignore"):
        shutil.copyfile(Path(__file__).resolve().parent / "fixture" / f, root / f)
    (root / "checkpoints").mkdir()
    for k in ["best", "other"]:
        (root / "checkpoints" / (k + ".pt")).write_bytes(k.encode())
    before = len(run("jobs", "--all"))
    opts = [
        "--include",
        "checkpoints/best.pt",
        "--out",
        "exp_v2",
        "--",
        "normal",
        "space and 空格",
        "--json",
        "$HOME",
    ]
    plan = run("run", "train.py", "--on", target, "--dry-run", *opts)
    assert plan["launcher"] == "python" and plan["warnings"] and len(run("jobs", "--all")) == before
    key = Path(td).name
    i = submit("--key", key, *opts)
    assert i == submit("--key", key, *opts)
    metrics = json.loads((verify(i) / "metrics.json").read_text())
    assert metrics["args"] == opts[5:] and metrics["weights"] == "best" and not metrics["other"]
    assert metrics["ngpus"] == 0 and metrics["port"] > 0
    second = run(
        "run", "--on", target, "--out", "outputs/socket", "--", "python", "-m", "train", "socket"
    )["id"]
    verify(second)
    outside = submit("--out", "outputs/other", "--", "outside")
    empty = submit("--out", "outputs/empty", "--", "empty")
    for j, reason in [(outside, "EXTRA"), (empty, "EMPTY")]:
        info = run("wait", j, code=5)
        assert info["state"] == "held" and info["code"] == reason and "clean" not in info
    saved = Path(td) / "rescued"
    assert run("rescue", outside, "files/unexpected.pt", "--to", saved)["retained"]
    assert (saved / "files/unexpected.pt").read_bytes() == b"important result"
    run("recover", outside, "--add", "unexpected.pt")
    run("recover", empty, "--accept-empty")
    assert verify(outside) == root / "outputs/other"
    assert (root / "unexpected.pt").read_bytes() == b"important result"
    verify(empty)
    bad = submit("--out", "outputs/bad", "--", "fail")
    info = run("wait", bad, code=5)
    assert info["ended"]["exit_code"] == 17 and info["clean"]["state"] == "absent"
    assert (
        Path(run("result", bad)["path"]) / "checkpoint.pt"
    ).read_bytes() == b"recoverable checkpoint"
    print("CPU integration passed", i, second, outside, empty, bad)
