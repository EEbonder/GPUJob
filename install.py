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
source = Path(__file__).resolve().parent / "src/gpujob"
marker = target / "installed"
if marker.is_file() and not marker.is_symlink() and entry.is_file() and not entry.is_symlink():
    prior = Path(marker.read_text())
    if prior.parent == target and "GPUJob managed launcher" in entry.read_text():
        unchanged = all(
            (prior / p.name).is_file() and p.read_bytes() == (prior / p.name).read_bytes()
            for p in source.glob("*.py")
        )
        if (
            unchanged
            and str(prior / "cli.py") in entry.read_text()
            and str(sys.executable) in entry.read_text()
        ):
            print(entry, "already current")
            sys.exit(0)
        if a.upgrade and (Path.home() / ".config" / a.name / "settings.toml").is_file():
            import subprocess, json

            status = json.loads(
                subprocess.check_output([str(entry), "service", "status", "--json"])
            )
            if status["data"]["running"] or status["data"]["outstanding"]:
                sys.exit("drain jobs and stop this installation before upgrading")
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
for f in source.glob("*.py"):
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
