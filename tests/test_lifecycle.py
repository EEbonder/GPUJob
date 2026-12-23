"""Single-root lifecycle and live-artifact contracts, without a GPU."""
import sys, tempfile, unittest, subprocess, hashlib
from pathlib import Path as P
from unittest.mock import patch
from types import SimpleNamespace

ROOT = P(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/gpujob"))
import worker as w
import history


class Lifecycle(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = P(t.name)

    def invoke(self, script, *args, ok=True):
        r = subprocess.run(
            [
                sys.executable,
                "-IB",
                str(ROOT / script),
                *args,
                "--root",
                str(self.base / "controller"),
                "--no-link",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode == 0, ok, r.stderr)

    def test_isolation(self):
        self.invoke("install.py", "--user")
        d = self.base / "controller"
        files = [d / "config/user", d / "runtime/receipts/x", d / "repo/test"]
        for f in files:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("kept")
        self.invoke("scripts/manage.py", "upgrade", "--apply")
        self.invoke("scripts/manage.py", "uninstall")
        self.assertTrue((d / "bin/gpujob").is_file())
        self.invoke("scripts/manage.py", "uninstall", "--apply")
        self.assertFalse((d / "app").exists())
        self.invoke("install.py", "--user")
        self.assertEqual([f.read_text() for f in files], ["kept"] * 3)

    def test_link(self):
        d = self.base / "controller"
        d.mkdir()
        (d / "app").symlink_to(self.base)
        self.invoke("install.py", "--user", ok=False)

    def test_stream_ack(self):
        d = self.base / "files/out/gpujob-stream/test"
        d.mkdir(parents=True)
        (d / "blob").write_bytes(b"data")
        p = dict(outputs=["out"], checkpoint_streams=dict(test=4))
        w.write(d / "publish.json", dict(step=1, files=dict(blob=w.stamp(d / "blob"))))
        entry = w.publications(self.base, p)[0]
        q = dict(key="test", id="example", sha=entry["sha"], step=1)
        (d / "blob").write_bytes(b"oops")
        with self.assertRaises(w.Problem):
            w.acknowledge(self.base, p, q)
        (d / "blob").write_bytes(b"data")
        ack = w.acknowledge(self.base, p, q)
        self.assertEqual(
            ack["sha256"], hashlib.sha256((d / "publish.json").read_bytes()).hexdigest()
        )
        self.assertEqual(w.publications(self.base, p), [])

    def test_limits(self):
        marker = self.base / "publish.json"
        for name in ["../outside", "/x", "publish.json", ".partial/x", "file"]:
            w.write(marker, dict(step=2, files={name: [10, "0" * 64]}))
            with self.assertRaises(w.Problem):
                w.marker_record(marker, 2)

    def test_no_replace(self):
        import delivery

        incoming = self.base / "new"
        dest = self.base / "already-here"
        incoming.write_bytes(b"new")
        expected = w.stamp(incoming)
        dest.write_bytes(b"old")
        with self.assertRaises(w.Problem):
            delivery.publish_file(incoming, dest, expected)
        self.assertEqual(dest.read_bytes(), b"old")
        self.assertTrue(incoming.exists())
        dest.unlink()
        delivery.publish_file(incoming, dest, expected)
        self.assertEqual(w.stamp(dest), expected)
        self.assertEqual(dest.stat().st_nlink, 1)
        self.assertFalse(incoming.exists())

    def test_readonly(self):
        row = dict(ref="v50:1", record="v50/records/abc.json")
        w.write(self.base / "archive-index.json", [row])
        d = self.base / "history/v50/records"
        d.mkdir(parents=True)
        w.write(d / "abc.json", dict(row, id=1, state="cancelled"))
        with patch.object(history, "CFG", self.base), patch.object(
            history, "work", return_value=self.base
        ):
            a = SimpleNamespace(cmd="show", id="v50:1")
            self.assertEqual(history.query(a)["state"], "cancelled")
            for cmd in ("cancel", "recover", "result"):
                with self.assertRaises(w.Problem):
                    history.query(SimpleNamespace(cmd=cmd, id=a.id))
