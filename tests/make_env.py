"""Generate a tiny offline wheel and a corresponding isolated pure-Python venv."""
from pathlib import Path
import zipfile, sys, venv, hashlib, base64, subprocess

base = Path(sys.argv[1]).absolute()
version = sys.argv[2] if len(sys.argv) > 2 else "1.0"
base.mkdir(exist_ok=True)
env = base / ".venv"
if not env.exists():
    venv.create(env, with_pip=False, symlinks=True)
site = Path(
    subprocess.check_output(
        [
            str(env / "bin/python"),
            "-I",
            "-c",
            'import sysconfig;print(sysconfig.get_path("purelib"))',
        ],
        text=True,
    ).strip()
)
assert env in site.parents
name = "tiny_gpujob_probe"
folder = base / "gpujob-wheels"
folder.mkdir(exist_ok=True)
dist = f"{name}-{version}.dist-info/"
records = {
    name + ".py": f"VERSION={version!r}\n",
    dist + "METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
    dist + "WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
}


def row(k, v):
    sha = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
    return f"{k},sha256={sha},{len(v)}\n"


records[dist + "RECORD"] = "".join(row(k, v) for k, v in records.items()) + dist + "RECORD,,\n"
with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as wheel:
    for k, v in records.items():
        wheel.writestr(k, v)
        dest = site / k
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(v)
(base / "train.py").write_text(
    """import sys,json,platform,os,tiny_gpujob_probe
from pathlib import Path
x=dict(version=tiny_gpujob_probe.VERSION,arch=platform.machine(),python=sys.executable,visible=os.environ['CUDA_VISIBLE_DEVICES'])
print(json.dumps(x))
(Path(os.environ['GPUJOB_OUTPUT'])/'env.json').write_text(json.dumps(x))
"""
)
(base / "gpujob.toml").write_text('requires = ["tiny_gpujob_probe"]\n')
print(base)
