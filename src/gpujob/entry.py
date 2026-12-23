"""The scheduler must not inherit project modules on sys.path."""
import os
from pathlib import Path
import sys


def main():
    os.environ["GPUJOB_PROGRAM"] = "gpujob"
    os.environ["GPUJOB_BIN"] = str(Path(sys.argv[0]).absolute())
    os.execv(
        sys.executable,
        [sys.executable, "-I", "-B", str(Path(__file__).with_name("cli.py")), *sys.argv[1:]],
    )
