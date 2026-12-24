"""Build an offline wheel and two source archives from the committed Git tree only."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import tempfile
import zipfile

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
out = parser.parse_args().output.absolute()
wheel_dir = out / "dist"
wheel_dir.mkdir(parents=True, exist_ok=True)
root = Path(__file__).resolve().parents[1]
version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
base = "GPUJob-" + version
prefix = "skills/gpujob-training/"
source = out / (base + ".zip")
skill = out / f"gpujob-training-{version}.zip"
if any(f.exists() for f in (source, skill, out / "SHA256SUMS")) or list(wheel_dir.glob("*.whl")):
    sys.exit("choose a new output directory")
commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
    sys.exit("commit or isolate outstanding changes before packaging")
with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    subprocess.run(
        ["git", "archive", "--format=zip", "--prefix=" + base + "/", "-o", str(source), commit],
        cwd=root,
        check=True,
    )
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(
        skill, "w", compression=zipfile.ZIP_DEFLATED
    ) as addon:
        for name in z.namelist():
            if name.startswith(base + "/" + prefix) and not name.endswith("/"):
                addon.writestr("gpujob-training/" + name.split(prefix, 1)[1], z.read(name))
        z.extractall(tmp)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-index",
            "--no-deps",
            "--no-build-isolation",
            "-w",
            str(wheel_dir),
            str(tmp / base),
        ],
        check=True,
        env=dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1"),
    )
    for path in ("README.md", "INSTALL_FOR_AGENT.md"):
        shutil.copyfile(tmp / base / path, out / path)
wheel = next(wheel_dir.glob(f"gpujob-{version}-*.whl"))
for pkg in (source, skill, wheel):
    with zipfile.ZipFile(pkg) as z:
        if z.testzip():
            sys.exit("corrupt archive")
(out / "SHA256SUMS").write_text(
    "".join(
        hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.relative_to(out).as_posix() + "\n"
        for p in [source, skill, wheel]
    ),
    encoding="ascii",
    newline="\n",
)
print(commit)
