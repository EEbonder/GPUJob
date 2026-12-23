"""Manage a source installation. Workspaces, user configuration and remote files stay intact."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=("upgrade", "rollback", "uninstall"))
parser.add_argument("--name", default="gpujob")
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()
if not re.fullmatch("gpujob[a-zA-Z0-9-]*", args.name):
    parser.error("invalid name")
home = Path.home() / ".local"
base = home / "share" / args.name
exe = home / "bin" / args.name
marker = base / "installed"
release = Path(marker.read_text())
if (
    exe.resolve() != exe
    or base.resolve() != base
    or release.parent != base
    or release.resolve() != release
    or "GPUJob managed launcher" not in exe.read_text()
    or str(release / "cli.py") not in exe.read_text()
):
    sys.exit("unmanaged installation")
if (Path.home() / ".config" / args.name / "settings.toml").is_file():
    state = json.loads(subprocess.check_output([str(exe), "service", "status", "--json"]))["data"]
    if state["running"] or state["outstanding"]:
        sys.exit("drain all jobs and stop this service first")
print(args.action, exe, release, "keeping configs, history, workers and results")
if not args.apply:
    sys.exit(0)
if args.action == "upgrade":
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve().parents[1] / "install.py"),
            "--user",
            "--name",
            args.name,
            "--upgrade",
        ],
        check=True,
    )
elif args.action == "rollback":
    backup = release / "previous-launcher"
    previous = [
        p
        for p in base.glob("release-*")
        if str(p / "cli.py") in backup.read_text() and p.resolve() == p
    ]
    if len(previous) != 1 or backup.is_symlink():
        sys.exit("cannot determine predecessor")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        f = Path(tmp) / "launcher"
        shutil.copy2(backup, f)
        os.replace(f, exe)
        marker.write_text(str(previous[0]))
else:
    backup = release / "uninstalled-launcher"
    if backup.exists():
        sys.exit("uninstall backup already exists")
    exe.rename(backup)
