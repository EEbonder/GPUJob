"""Install the controller into the caller's home. Never edit shell configuration."""
from pathlib import Path
import os, sys, shutil, re, argparse, tempfile

os.umask(0o077)
if sys.version_info < (3, 11):
    sys.exit("controller needs Python 3.11+ (worker: system Python 3.7+)")
parser = argparse.ArgumentParser()
parser.add_argument("--user", action="store_true", required=True)
parser.add_argument("--name", default="gpujob")
parser.add_argument("--upgrade", action="store_true")
a = parser.parse_args()
if not re.fullmatch("gpujob[a-zA-Z0-9-]*", a.name):
    sys.exit("invalid install name")
root = Path.home() / ".local"
entry = root / "bin" / a.name
target = root / "share" / a.name
if os.path.lexists(entry) and (
    not a.upgrade or entry.is_symlink() or "GPUJob managed launcher" not in entry.read_text()
):
    sys.exit("entry exists; select --name or use --upgrade")
if target.exists() and (not a.upgrade or not (target / "installed").is_file()):
    sys.exit("installation conflict")
if target.is_symlink() or entry.parent.is_symlink():
    sys.exit("unsafe installation link")
target.mkdir(parents=True, exist_ok=True)
entry.parent.mkdir(parents=True, exist_ok=True)
version = Path(tempfile.mkdtemp(dir=target, prefix="release-"))
for f in (Path(__file__).resolve().parent / "src/gpujob").glob("*.py"):
    compile(f.read_bytes(), str(f), "exec")
    shutil.copyfile(f, version / f.name)
program = """#!/usr/bin/python3 -IB
# GPUJob managed launcher
import os,sys,json
from pathlib import Path
program=%r
interpreter=%r
cli=%r
os.environ['GPUJOB_PROGRAM']=program
os.environ['GPUJOB_BIN']=str(Path(__file__).resolve())
if not Path(interpreter).is_file():
 msg="Controller Python unavailable. Verify the interpreter volume before continuing."
 print(json.dumps(dict(ok=False,error=dict(code='MOUNT',message=msg,next='findmnt'))) if '--json' in sys.argv else msg)
 sys.exit(4)
os.execv(interpreter,[interpreter,'-I','-B',cli]+sys.argv[1:])
""" % (
    a.name,
    sys.executable,
    str(version / "cli.py"),
)
new = version / "launcher"
new.write_text(program)
new.chmod(0o700)
if entry.is_file():
    shutil.copy2(entry, version / "previous-launcher")
os.replace(new, entry)
(target / "installed").write_text(str(version))
print(entry)
