"""Isolated 5.1 contracts. Tests do not require SSH or GPU access."""
import sys, os, tempfile, json, unittest, subprocess
from pathlib import Path as P
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "src/gpujob"))
import worker as w, config as c, agentops as peer, cluster, mappings as m, environments as e, project as pr, scheduler as sc


class Contracts(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = P(td.name)
        self.base = self.root / "samples"
        self.base.mkdir()
        self.location = dict(path=str(self.base), mount=w.mount(self.base))
        self.cfg = self.root / "configuration"
        self.enterContext(patch.object(c, "CFG", self.cfg))
        self.enterContext(patch.object(pr, "CFG", self.cfg))

    def test_readonly_before_setup(self):
        script = P(c.__file__).with_name("cli.py")
        for command in (
            [],
            ["discover", "--json", "--ssh-config", str(self.base / "empty")],
            ["status", "--json"],
            ["doctor", "--json"],
            ["plan", "--json", "train.py"],
        ):
            p = subprocess.run(
                [sys.executable, "-I", "-B", str(script), *command],
                capture_output=True,
                text=True,
                env=dict(os.environ, GPUJOB_CONFIG=str(self.cfg)),
            )
            if command:
                x = json.loads(p.stdout)
                self.assertEqual(1, x["schema"])
                self.assertEqual(x["ok"], command[0] == "discover")
            self.assertFalse(self.cfg.exists())

    def test_static_ssh(self):
        nested = self.base / "hosts"
        cfg = self.base / "config"
        cfg.write_text(
            "Host lab lab !foo *.net *\nInclude " + str(nested) + '\nMatch exec "false"\n'
        )
        nested.write_text("Host=alpha other\nInclude " + str(cfg) + "\n")
        with patch.object(subprocess, "run", side_effect=AssertionError("unexpected subprocess")):
            self.assertEqual(cluster.aliases(cfg), ["alpha", "lab", "other"])

    def test_same_stat_different_content(self):
        p = self.base / "x"
        p.write_bytes(b"1234")
        before = p.stat()
        expect = w.stamp(p)
        p.write_bytes(b"4321")
        os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns))
        x = peer.compare(None, dict(location=self.location, items={"x": expect, "y": expect}))
        self.assertEqual(x, dict(x="conflict", y="missing"))
        self.assertEqual(p.read_bytes(), b"4321")

    def test_permission_and_mount_are_not_missing(self):
        q = dict(location=self.location, items={"item": [4, "digest"]})
        with patch.object(w, "stamp", side_effect=PermissionError()):
            with self.assertRaises(w.Problem) as err:
                peer.compare(None, q)
            self.assertEqual(err.exception.code, "PERMISSION")
        with patch.object(w, "mount", return_value=["/else", "x", "x", "/"]):
            with self.assertRaises(w.Problem) as err:
                peer.compare(None, q)
            self.assertEqual(err.exception.code, "MOUNT")

    def test_manifest_escape_and_digest(self):
        path = self.base / "list"
        path.write_text("../not-allowed\n")
        with self.assertRaises(w.Problem):
            list(m.lines(path))
        with self.assertRaises(w.Problem):
            m.check_pin([5, "abc"], {"sha256": "bad"}, "x")
        (self.base / "real").touch()
        (self.base / "link").symlink_to(self.base / "real")
        with self.assertRaises(w.Problem):
            peer.compare(None, dict(location=self.location, items={"link": [0, ""]}))

    def test_longest_directory_boundary(self):
        reg = dict(a=dict(main=self.location), b=dict(main=dict(path=str(self.base / "sub"))))
        self.assertEqual(m.match(self.base / "sub/a", reg, "main"), "b")
        self.assertEqual(m.match(self.base / "sub-1/a", reg, "main"), "a")
        self.assertIsNone(m.match(self.root / "samples2/a", reg, "main"))

    def test_limits_are_separate(self):
        limit = m.budget(["data=0", "model=1"])
        m.enforce(dict(model=4), limit)
        with self.assertRaises(w.Problem):
            m.enforce(dict(model=0, data=1), limit)

    def test_activation_outside_manager(self):
        with patch.dict(os.environ, {"VIRTUAL_ENV": str(self.base)}):
            with self.assertRaises(w.Problem) as err:
                e.activation()
            self.assertEqual(err.exception.code, "SOURCE_ENV")

    def test_locks(self):
        p = self.base / "requirements.lock"
        p.write_text("example==1.0\n")
        req, old = e.pins(self.base)
        self.assertEqual(req, {"example": "1.0"})
        (self.base / "train.py").touch()
        self.assertEqual(old, e.pins(self.base)[1])
        p.write_text("example==1.1\n")
        self.assertNotEqual(old, e.pins(self.base)[1])
        p.write_text("example>=1.0\n")
        with self.assertRaises(w.Problem):
            e.pins(self.base)

    def test_failed_build_retry_and_integrity(self):
        vol = w.initialize(self.root / "work", "test", True)
        root = w.guard(vol)
        py = peer.inspect_python(sys.executable)
        recipe = dict(
            method="rebuild",
            base=sys.executable,
            platform=py["fingerprint"],
            payload={},
            pins={},
            peak=1024,
            imports=[],
        )
        key = w.digest(recipe)
        q = dict(key=key, recipe=recipe, reserve=0, op="env_build")
        with patch.object(peer, "run_tool", side_effect=w.Problem("BUILD", "injected failure")):
            with self.assertRaises(w.Problem):
                peer.env_request(root, q)
        self.assertFalse((root / "managed-envs" / key).exists())
        r = peer.env_request(root, q)
        self.assertTrue(r["ready"])
        with open(root / "managed-envs" / key / "pyvenv.cfg", "a") as h:
            h.write("\n# changed\n")
        with self.assertRaises(w.Problem):
            peer.env_request(root, dict(q, op="env_lookup"))

    def test_lost_ack_does_not_launch_twice(self):
        a = dict(id=1, state="starting", cancel=False, uuid="a" * 32)
        d = self.base
        w.write(d / "plan", {})
        w.write(d / "request", {})
        w.write(d / "node", dict(volume=dict(work=str(self.root)), ssh="peer"))
        w.write(d / "staged", True)
        calls = []

        def rpc(a, op, **kw):
            calls.append(op)
            if op == "start":
                raise w.Problem("LINK", "ack lost")
            if "start" in calls:
                return dict(state="running", proof={"id": a["uuid"]})
            return dict(state="prepared")

        with patch.object(sc, "job", return_value=a), patch.object(
            sc, "archive", return_value=d / "missing"
        ), patch.object(sc, "directory", return_value=d), patch.object(
            sc, "job_rpc", side_effect=rpc
        ), patch.object(
            sc, "sync_log"
        ), patch.object(
            sc, "change"
        ):
            with self.assertRaises(w.Problem):
                sc.tick(1)
            sc.tick(1)
        self.assertEqual(calls.count("start"), 1)

    def test_container_argv_simulation(self):
        p = dict(
            id="a" * 32,
            cwd=".",
            uuids=["GPU-a", "GPU-b"],
            image="sha256:" + "a" * 64,
            resources={},
            route=dict(paths={}, hard={}),
        )
        for k in ("files", "tmp", "cache"):
            (self.base / k).mkdir()
        with patch.object(peer, "docker_status", return_value=dict(rootless=True)):
            cmd = peer.docker_argv(self.base, p, {"GPUJOB_NGPUS": "2"}, ["python", "train.py"])
        self.assertIn("--read-only", cmd)
        self.assertIn("--network=none", cmd)
        self.assertIn('"device=GPU-a,GPU-b"', cmd)
        self.assertNotIn("--privileged", cmd)
        self.assertNotIn("docker.sock", " ".join(cmd))

    def test_prevent_active_cache_prune(self):
        self.cfg.mkdir()
        a = SimpleNamespace(op="prune", name="peer", target="a" * 64, apply=True)
        with patch.object(c, "nodes", return_value={"peer": {}}), patch.object(
            cluster, "active", return_value=[2]
        ), patch.object(c, "rpc") as rpc:
            with self.assertRaises(w.Problem) as error:
                e.cli(a)
            self.assertEqual(error.exception.code, "BUSY")
            rpc.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
