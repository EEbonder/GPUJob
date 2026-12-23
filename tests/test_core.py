"""Linux only. All destructive scenarios use mocks or private, temporary fixtures."""
import contextlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path as P
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "src/gpujob"))
import config as c
import project as pr
import scheduler as sc
import worker as w


class Isolated(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = P(temp.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.work = self.base / "workspace"
        self.volume = w.initialize(self.work, "synthetic", True)
        self.node = dict(name="lab", ssh="", volume=self.volume)
        self.patch(c, "CFG", self.base / "cfg")
        self.patch(pr, "CFG", c.CFG)
        self.patch(sc, "LOG", c.CFG / "service.log")
        c.save_toml(c.CFG / "settings.toml", dict(local="lab", reserve_gib=0))
        c.save_toml(c.CFG / "nodes/lab.toml", self.node)
        self.j = "a" * 32
        self.token = "b" * 32
        self.r = w.workspace(self.volume, self.j, self.token, True)[1]
        self.meta = self.r / "meta"
        self.p = dict(
            id=self.j,
            files={},
            outputs=["outputs"],
            cards=[],
            resources={},
            python=sys.executable,
            env={},
            argv=["train.py"],
            launcher="python",
        )
        self.final = dict(start=None, ended=1, state="failed", exit_code=1)
        w.write(self.meta / "plan", self.p)
        w.write(self.meta / "final", self.final)

    def patch(self, module, key, value):
        m = patch.object(module, key, value)
        m.start()
        self.addCleanup(m.stop)

    def call(self, op, **kw):
        q = dict(id=self.j, op=op, token=self.token, plan=self.p, extra=[], accept_empty=False)
        q.update(kw)
        return w.dispatch(self.volume, q)

    @contextlib.contextmanager
    def problem(self, code):
        with self.assertRaises(w.Problem) as e:
            yield
        self.assertEqual(e.exception.code, code)

    def output(self):
        path = self.r / "files/outputs/save.pt"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"result")
        return path

    def test_collection_outside_submitting_bind(self):
        host = [str(self.base), "ext4", "fabc7654-ef01", "/"]
        submitted = [str(self.work), "ext4", host[2], "/workspace"]
        with patch.object(w, "mount", return_value=host):
            w.check_mount(self.work / "outputs", submitted)
            for other in (
                submitted[:2] + ["ff123456", "/workspace"],
                submitted[:3] + ["/another"],
                submitted[:3] + ["/"],
            ):
                with self.problem("MOUNT"):
                    w.check_mount(self.work / "outputs", other)
        with patch.object(w, "mount", return_value=host[:2] + ["tmpfs", "/"]):
            with self.problem("MOUNT"):
                w.check_mount(self.work, submitted[:2] + ["tmpfs", "/workspace"])

    def test_exact_bind_preserves_original_identity(self):
        base = [str(self.base), "ext4", "volume", "/"]
        child = [str(self.work), "ext4", "volume", "/workspace"]
        with patch.object(w, "mount", side_effect=[child, base]):
            w.check_mount(self.work, base)
        with patch.object(
            w, "mount", side_effect=[child, [str(self.base), "ext4", "different", "/"]]
        ):
            with self.problem("MOUNT"):
                w.check_mount(self.work, base)
        with patch.object(w, "mount", return_value=child[:3] + ["/another"]):
            with self.problem("MOUNT"):
                w.check_mount(self.work, base)

    def test_registration_mismatch(self):
        with self.problem("IDENTITY"):
            self.call("probe", volume="not-this-machine")

    def test_busy_queue_and_cancel(self):
        sc.schema()
        with sc.db() as db:
            db.execute(
                "INSERT INTO jobs(id, uuid, state, node, target) VALUES(?, ?, ?, ?, ?)",
                (1, self.j, "queued", "lab", "lab:auto:4"),
            )
        d = sc.directory(sc.job(1))
        d.mkdir()
        data = dict(on="lab:auto:4", busy="queue")
        self.patch(sc, "candidate", lambda *_: dict(busy=True, available=[2, 5]))
        sc.allocate(sc.job(1), data, d)
        a = sc.job(1)
        self.assertEqual((a["node"], a["state"], a["cards"]), ("lab", "queued", "[]"))
        self.assertFalse((d / "plan").exists())
        sc.allocate(dict(a, cancel=1), data, d)
        self.assertEqual(sc.job(1)["state"], "cancelled")

    def test_service_lock_is_released(self):
        p = self.work / "scheduler.lock"
        self.assertFalse(sc.alive())
        with w.lock(p):
            self.assertTrue(sc.alive())
        self.assertFalse(sc.alive())

    def test_unknown_module(self):
        with self.problem("ENV"):
            self.call("probe", python=sys.executable, requires=["gpujob_absent_example_qqq"])

    def test_missing_volume_even_with_directory(self):
        with patch.object(w, "mount", return_value=["/", "ext4", "different", "/"]):
            with self.problem("MOUNT"):
                self.call("prepare")
        self.assertTrue(self.r.exists())

    def test_wrong_marker(self):
        w.write(self.work / ".volume", {})
        with self.problem("MOUNT"):
            w.guard(self.volume)

    def test_disk_pressure(self):
        with patch.object(w.shutil, "disk_usage", return_value=SimpleNamespace(free=100)):
            with self.problem("SPACE"):
                w.capacity(self.work, 90, 11)

    def test_wrong_owner_and_symlink(self):
        with self.problem("IDENTITY"):
            self.call("manifest", token="f" * 32)
        (self.r / "files/other").symlink_to(self.root)
        with self.problem("PATH"):
            self.call("manifest")

    def test_empty_and_new_outputs(self):
        with self.problem("EMPTY"):
            self.call("manifest")
        self.output()
        (self.r / "files/new.pt").write_bytes(b"more")
        with self.problem("EXTRA"):
            self.call("manifest", accept_empty=True)
        z = self.call("manifest", extra=["new.pt"])
        self.assertIn("files/new.pt", z["files"])
        self.assertTrue(self.r.exists())

    def test_unknown_root_and_scratch(self):
        self.output()
        (self.r / "tmp/ckpt.pt").write_bytes(b"save")
        with self.problem("EXTRA"):
            self.call("manifest")
        (self.r / "outside").write_bytes(b"other")
        with self.problem("EXTRA_ROOT"):
            self.call("manifest")

    def test_changed_output_after_manifest(self):
        f = self.output()
        z = self.call("manifest")
        f.write_bytes(b"changed")
        with self.problem("CHECKSUM"):
            self.call("clean", receipt=z["receipt"], files=z["files"])
        self.assertTrue(f.exists())

    def test_partial_shard(self):
        f = self.output().with_name("model.index.json")
        w.write(f, dict(weight_map={"data": "missing.bin"}))
        with self.problem("CHECKSUM"):
            self.call("manifest")

    def test_resource_drift_and_readonly_plan(self):
        f = self.root / "example"
        f.write_bytes(b"data")
        x = dict(
            path=str(self.root), mount=w.mount(self.root), files=w.tree(self.root), version="test"
        )
        self.call("validate", resource=x, strict=True, save=False)
        self.assertFalse(list((self.work / "cache").iterdir()))
        self.call("validate", resource=x, strict=False)
        f.write_bytes(b"bad!")
        with self.problem("CHECKSUM"):
            self.call("validate", resource=x, strict=False)
        self.assertEqual(f.read_bytes(), b"bad!")

    def test_old_boot_never_relaunch(self):
        (self.meta / "final").unlink()
        w.write(
            self.meta / "start", dict(pid=os.getpid(), birth=w.birth(os.getpid()), boot="other")
        )
        with self.problem("INTERRUPTED"):
            self.call("start")
        self.assertTrue(self.meta.exists())

    def test_cleanup_after_verified_receipt(self):
        self.output()
        z = self.call("manifest")
        for _ in range(2):
            self.assertEqual(
                "absent", self.call("clean", receipt=z["receipt"], files=z["files"])["state"]
            )

    def test_lock_port_and_release(self):
        a, lock = w.master_port(self.work)
        b, second = w.master_port(self.work)
        with lock, second:
            self.assertNotEqual(a, b)
            with self.problem("BUSY"):
                w.lock(P(lock.name))
        with w.lock(P(lock.name)):
            pass

    def test_include_and_ignore(self):
        (self.root / "checkpoints").mkdir()
        for k in ("checkpoints/best.pt", "checkpoints/other.pt", "a.tmp", "train.py", ".env"):
            (self.root / k).write_text('os.environ.setdefault("CUDA_VISIBLE_DEVICES","")')
        (self.root / ".gpujobignore").write_text("# files\n*.tmp\n")
        items, extra, _, warnings = pr.discover(self.root, ["exp"], ["checkpoints/best.pt"], None)
        self.assertEqual(extra, {"checkpoints/best.pt"})
        self.assertEqual(set(items), extra | {"train.py", ".gpujobignore"})
        self.assertTrue(warnings)
        for k in ("../escape", ".env", "/root"):
            with self.problem("PATH"):
                pr.discover(self.root, ["exp"], [k], None)

    def test_launcher_no_memory_and_raw(self):
        for f in ("train.py", "infer.py"):
            (self.root / f).touch()
        (self.root / "gpujob.toml").write_text('[scripts."train.py"]\nlauncher="torchrun"')
        with contextlib.chdir(self.root):
            self.assertEqual("torchrun", pr.resolve("train.py", [])[3])
            self.assertEqual("python", pr.resolve("infer.py", [])[3])
            for cmd in [
                ["python", "-m", "train", "--json"],
                ["accelerate", "launch", "a b"],
                ["deepspeed", "s.py", ";", "*"],
            ]:
                self.assertEqual(pr.resolve(None, cmd)[2:], (cmd, "argv"))

    def test_argv_and_port(self):
        self.p.update(
            launcher="torchrun",
            cards=[0, 2, 5],
            argv=["train.py", "{gpus}", "{port}", "$(touch file)"],
        )
        cmd, _ = w.command(self.p, self.r, 30345)
        self.assertIn("--nproc-per-node=3", cmd)
        self.assertIn("--master-port=30345", cmd)
        self.assertEqual(["3", "30345", "$(touch file)"], cmd[-3:])

    def test_noncontiguous_and_queue(self):
        dev = [
            dict(index=i, state="idle" if i in (0, 2, 4, 7) else "busy", uuid="gpu-" + str(i))
            for i in range(8)
        ]

        def probe(node, op, **q):
            self.assertEqual(node["name"], "lab")
            return dict(
                host=self.volume["host"],
                time=time.time(),
                devices=dev,
                python=sys.executable,
                free=10**9,
            )

        self.patch(pr, "rpc", probe)
        d = dict(
            on="lab:auto:4",
            prefer=None,
            mask=None,
            env="system",
            bytes=1,
            bindings={},
            spec=dict(peak=1, reserve=1),
        )
        self.assertEqual([0, 2, 4, 7], pr.candidate(d, set())["spec"]["cards"])
        self.assertTrue(pr.candidate(d, {("lab", 4)})["busy"])
        self.assertTrue(pr.candidate(dict(d, on="lab:0-3"), set())["busy"])
        self.assertEqual(pr.targets("lab:1,3")[2], [1, 3])
        with self.problem("INVALID"):
            pr.targets("lab:0-2,2")

    def test_status_never_requests_write_access(self):
        path = self.work / "scheduler.lock"
        path.touch()
        with patch.object(sc, "lock", side_effect=AssertionError("write lock")):
            self.assertFalse(sc.alive())
            with w.lock(path):
                self.assertTrue(sc.alive())

    def test_network_timeout(self):
        with patch.object(c.sp, "run", side_effect=c.sp.TimeoutExpired("ssh", 5)):
            with self.problem("LINK"):
                c.transport(["ssh"], b"", 5)

    def test_transfer_failure_damage_restart(self):
        self.output()
        a = dict(id=1, uuid=self.j, origin=str(self.root))
        self.p.update(
            destinations={
                "outputs": dict(path=str(self.root / "outputs"), mount=w.mount(self.root))
            },
            source_mount=w.mount(self.root),
        )
        d = sc.directory(a)
        d.mkdir()
        w.write(d / "request", dict(token=self.token))
        w.write(d / "ended", self.final)
        w.write(d / "stats", {})
        n = dict(self.node, ssh="mock")
        self.p["reserve"] = 0
        w.write(self.meta / "plan", self.p)
        log = []

        def rpc(a, op, **kw):
            log.append(op)
            return self.call(op, **kw)

        self.patch(sc, "job_rpc", rpc)
        self.patch(sc, "change", lambda *a, **k: None)

        def transfer(n, r, tmp, keys, push):
            for name in keys:
                w.copy(r / name, tmp / name)
            if mode == "link":
                raise w.Problem("TRANSFER", "disconnected")
            if mode == "damage":
                (tmp / "files/outputs/save.pt").write_bytes(b"damage")
            return {}

        self.patch(sc.delivery, "transfer", transfer)

        def attempt():
            sc.finish(a, d, n, self.p, self.r, dict(plan=self.p, extra=[], accept_empty=False))

        for mode, code in [("link", "TRANSFER"), ("damage", "CHECKSUM")]:
            with self.problem(code):
                attempt()
            self.assertNotIn("clean", log)
            self.assertFalse(sc.archive(a).exists())
            self.assertTrue(self.r.is_dir())
        mode = "ok"
        with patch.object(
            sc, "change", side_effect=w.Problem("LINK", "controller died after receipt")
        ):
            with self.problem("LINK"):
                attempt()
        self.assertTrue(self.r.exists())
        attempt()
        self.assertFalse(self.r.exists())
        self.assertTrue((d / "clean").exists())
        self.assertNotIn("start", log)
        self.assertTrue((self.root / "outputs/save.pt").is_file())
        self.assertFalse((sc.archive(a) / "files").exists())
        self.assertFalse((self.work / "results").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
