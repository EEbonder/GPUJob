"""Manage a single installation. Always preview unless --apply is present."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install import configure

if __name__ == "__main__":
    configure("manage")
