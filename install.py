"""Install one replaceable application, independent of the checkout and user data."""
import argparse, fcntl, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path as P

LAUNCHER = """#!/usr/bin/python3 -IB
# GPUJob managed launcher
import os,sys,fcntl
from pathlib import Path
root = Path(__file__).resolve().parents[1]
fd = os.open(str(root/'.install.lock'),os.O_RDONLY)
fcntl.flock(fd,fcntl.LOCK_SH)
os.set_inheritable(fd,True)
os.environ.update(GPUJOB_ROOT=str(root), GPUJOB_CONFIG=str(root/'config'),
                  GPUJOB_PROGRAM=%r, GPUJOB_BIN=str(root/'bin'/%r))
python=%r
if not Path(python).is_file():
 sys.exit('Controller Python unavailable. Check mounts and interpreter.')
os.execv(python,[python,'-I','-B',str(root/'app/cli.py')]+sys.argv[1:])
"""


def require(test, msg):
    if not test:
        sys.exit(msg)


def hashes(path):
    result = {}
    for f in path.iterdir():
        require(not f.is_symlink() and f.is_file(), "unexpected application entry")
        if f.name != ".manifest":
            result[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    return result


def check(path):
    require(
        path.is_dir()
        and path.resolve() == path
        and (path / ".manifest").is_file()
        and hashes(path) == json.loads((path / ".manifest").read_text())
        and "GPUJob managed launcher" in (path / "launcher").read_text(),
        "unmanaged or modified program directory: " + str(path),
    )


def configure(action="install"):
    os.umask(0o077)
    require(sys.version_info >= (3, 11), "use Python 3.11+")
    p = argparse.ArgumentParser()
    manage = action != "install"
    if manage:
        p.add_argument("action", choices=["upgrade", "rollback", "uninstall"])
        p.add_argument("--apply", action="store_true")
    else:
        p.add_argument("--user", action="store_true", required=True)
        p.add_argument("--upgrade", action="store_true")
    p.add_argument("--root", type=P)
    p.add_argument("--no-link", action="store_true")
    p.add_argument("--name", default="gpujob")
    a = p.parse_args()
    action = a.action if manage else ("upgrade" if a.upgrade else "install")
    require(re.fullmatch("gpujob[a-zA-Z0-9-]*", a.name), "invalid install name")
    link = P.home() / ".local/bin" / a.name
    base = a.root or (
        link.readlink().parent.parent
        if link.is_symlink() and not a.no_link
        else P.home() / ".local/share" / a.name
    )
    base = base.expanduser().absolute()
    exe = base / "bin" / a.name
    app = base / "app"
    previous = base / "backups/previous"
    require(
        base.resolve() == base and base != P.home() and len(base.parts) >= 3,
        "choose a dedicated absolute directory",
    )
    require(
        not os.path.lexists(link) or a.no_link or (link.is_symlink() and link.readlink() == exe),
        "user entry conflict",
    )
    require(
        not os.path.lexists(exe) or (exe.is_symlink() and str(exe.readlink()) == "../app/launcher"),
        "entry conflict",
    )
    for x in [
        "app",
        "bin",
        "backups",
        "config",
        "logs",
        ".install.lock",
        "runtime",
        "backups/previous",
    ]:
        require((base / x).resolve() == base / x, "unsafe install path: " + x)
    if not app.exists():
        require(
            action == "install"
            and (
                not base.exists()
                or not (
                    {x.name for x in base.iterdir()}
                    - {
                        "repo",
                        ".install.lock",
                        "bin",
                        "config",
                        "logs",
                        "runtime",
                        "backups",
                        "fixtures",
                        "cache",
                        "results",
                    }
                )
            ),
            "use a new installation root or migrate legacy files first",
        )
    else:
        check(app)
    first = (
        action == "install" and not app.exists() and not (base / "config/settings.toml").exists()
    )
    print(action, base, "(configuration, runtime and results kept)")
    if manage and not a.apply:
        return
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        base.stat().st_uid == os.getuid() and not base.stat().st_mode & 0o022,
        "root must be owned by you and not writable by others",
    )
    with (base / ".install.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("active controller: drain jobs and stop service first")
        if previous.exists():
            check(previous)
        if app.exists():
            check(app)
            if (base / "config/settings.toml").exists():
                status = json.loads(
                    subprocess.check_output(
                        [sys.executable, "-IB", str(app / "cli.py"), "service", "status", "--json"],
                        env=dict(
                            os.environ, GPUJOB_CONFIG=str(base / "config"), GPUJOB_ROOT=str(base)
                        ),
                    )
                )["data"]
                require(
                    not status["running"] and not status["outstanding"],
                    "drain jobs and stop service first",
                )
        if action == "uninstall":
            if not a.no_link and link.is_symlink():
                link.unlink()
            if exe.is_symlink():
                exe.unlink()
            shutil.rmtree(app)
            return
        for d in ("bin", "logs", "backups", "config"):
            (base / d).mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            stage = P(temp) / "next"
            if action == "rollback":
                check(previous)
                shutil.copytree(previous, stage)
            else:
                stage.mkdir()
                for f in (P(__file__).resolve().parent / "src/gpujob").glob("*.py"):
                    compile(f.read_bytes(), str(f), "exec")
                    shutil.copyfile(f, stage / f.name)
                (stage / "launcher").write_text(LAUNCHER % (a.name, a.name, sys.executable))
                (stage / "launcher").chmod(0o700)
                (stage / ".manifest").write_text(json.dumps(hashes(stage), sort_keys=True))
            check(stage)
            subprocess.run([sys.executable, "-IB", str(stage / "cli.py"), "--version"], check=True)
            changed = not app.exists() or hashes(stage) != hashes(app)
            if changed:
                require(not app.exists() or action != "install", "use --upgrade")
                if app.exists():
                    if previous.exists():
                        previous.rename(P(temp) / "older")
                    app.rename(previous)
                try:
                    stage.rename(app)
                except BaseException:
                    if previous.exists() and not app.exists():
                        previous.rename(app)
                    raise
            if not exe.is_symlink():
                exe.symlink_to("../app/launcher")
            if not a.no_link and not link.is_symlink():
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(exe)
            print(exe)
            if first:
                cmd = str(exe) if a.no_link else a.name
                print(f"Installed / 安装成功 · {exe} · {cmd} init → {cmd} config · {cmd} --help")


if __name__ == "__main__":
    configure()
