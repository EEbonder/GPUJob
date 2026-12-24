"""No network, no training scripts, no GPU allocation."""
import contextlib
import json
import os
from pathlib import Path as P
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

SRC = P(__file__).resolve().parents[1] / "src/gpujob"
sys.path.insert(0, str(SRC))
import cli
import config as c
import preferences
import profiles
import project
import worker


class FirstUse(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.cfg = P(tmp) / "control"
        self.cfg.mkdir()
        self.enterContext(patch.object(c, "CFG", self.cfg))
        self.enterContext(patch.object(cli, "CFG", self.cfg))
        self.p = P(tmp) / "demo"
        self.p.mkdir()
        self.enterContext(contextlib.chdir(self.p))
        for f in ("train.py", "infer.py"):
            (self.p / f).write_text("raise SystemExit('must never run')")
        self.nodes = {"one": dict(name="one", ssh="", gpu_pool=[0, 2, 4])}
        self.enterContext(patch.object(c, "nodes", return_value=self.nodes))
        self.enterContext(patch.object(project, "nodes", return_value=self.nodes))
        self.enterContext(
            patch.object(cli, "inspect_nodes", return_value={"nodes": [{"devices": []}]})
        )

    def config(self, *args):
        a = cli.parser().parse_args(["config", *args])
        a.json = True
        return preferences.command(a)

    def test_disk_identity_system_space_and_writes(self):
        path = self.p / "work"
        with patch.object(worker, "mount", return_value=["/", "ext4", "fake", "/"]):
            self.assertEqual(worker.work_info(path)["error"], "MOUNT")
        with patch("os.access", return_value=False):
            self.assertEqual(worker.work_info(path, True)["error"], "PERMISSION")
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=1, used=99, total=100)):
            self.assertEqual(worker.work_info(path, True)["error"], "SPACE")
        with self.assertRaises(worker.Problem):
            worker.initialize(path, "x", True, "wrong")
        self.assertFalse(path.exists())
        with self.assertRaises(worker.Problem):
            worker.work_info(path / "missing", True)
        path.mkdir()
        self.assertEqual(worker.work_info(path, True)["error"], "CONFLICT")
        self.assertFalse(any(path.iterdir()))

    def test_probe_no_creation(self):
        dst = self.p / "work"
        v = worker.work_options("tool", str(dst))
        self.assertTrue(v["choices"][0]["identity"])
        self.assertFalse(dst.exists())
        link = self.p / "mirror"
        link.symlink_to(self.p)
        with self.assertRaises(worker.Problem):
            worker.work_info(link / "x", True)

    def test_detect_nested_and_plain(self):
        self.assertEqual(self.config()["project"], str(self.p))
        inner = self.p / "pkg"
        inner.mkdir()
        with contextlib.chdir(inner):
            self.assertEqual(profiles.locate()[0], self.p)
            (inner / "pyproject.toml").touch()
            self.assertEqual(profiles.locate()[0], inner)
        for f in [P.home(), P("/usr/bin"), self.p / ".venv/bin", self.cfg]:
            self.assertFalse(profiles.allowed(f))

    def test_duration_and_preview(self):
        v = self.config("apply", "--on", "one:auto:2", "--timeout", "2h", "--preview")
        self.assertFalse(v["saved"])
        self.assertEqual(v["values"]["timeout"], 7200)
        self.assertIsNone(v["estimated_upload"])
        self.assertFalse(profiles.overlay(self.p).exists())
        for bad in ("-1", "-1m", "30ms", "2147483648", "1.5h"):
            with self.assertRaises(worker.Problem):
                profiles.seconds(bad)

    def test_handwritten_and_precedence(self):
        f = self.p / "gpujob.toml"
        body = '# notes\non="one:cpu"\ntimeout=40\nextra=23\n[scripts."train.py"]\ntimeout=0\n'
        f.write_text(body)
        self.config("apply", "--on", "one:0,2", "--timeout", "20m")
        self.assertEqual(self.config("get", "timeout", "--entry", "train.py")["value"], 0)
        self.assertEqual(self.config("get", "timeout", "--entry", "infer.py")["value"], 1200)
        self.config("apply", "--entry", "infer.py", "--on", "one:4", "--busy", "fail")
        v = self.config("get", "--entry", "infer.py")
        self.assertEqual(v["sources"]["on"], "entry")
        self.assertEqual(self.config("get", "on", "--entry", "train.py")["value"], "one:0,2")
        self.config("reset", "--entry", "infer.py")
        self.assertEqual(self.config("get", "on", "--entry", "infer.py")["value"], "one:0,2")
        with self.assertRaises(worker.Problem):
            self.config("apply", "--on", "one:cpu", "--write-project")
        self.config("reset")
        self.assertEqual(self.config("get", "on")["value"], "one:cpu")
        self.assertEqual(f.read_text(), body)

    def test_portable_and_registration(self):
        self.config("apply", "--on", "one:cpu", "--write-project")
        c.save_toml(
            self.cfg / "projects" / "imported.toml",
            dict(source=str(self.p), name="imported", timeout=3),
        )
        v = self.config()
        self.assertEqual(v["timeout"], 3)
        self.assertTrue(v["shadowed"])
        self.assertEqual(v["project_name"], "imported")

    def test_stale_revision_corruption(self):
        revision = self.config()["revision"]
        self.config("apply", "--timeout", "0")
        with self.assertRaises(worker.Problem):
            self.config("apply", "--expect", revision, "--timeout", "60")
        file = profiles.overlay(self.p)
        file.write_text("[invalid")
        with self.assertRaises(worker.Problem):
            self.config("apply", "--timeout", "60")
        self.assertEqual(file.read_text(), "[invalid")

    def test_bindings_and_cli_override(self):
        c.save_toml(self.cfg / "maps" / "demo.toml", dict(one=dict(path="/example")))
        self.config("apply", "--bind", "IMAGES=map:demo", "--on", "one:cpu")
        self.assertEqual(self.config()["bindings"]["IMAGES"]["kind"], "map")
        self.assertEqual(c.resource("map:demo", "one")["files"], {})
        v, s = profiles.resolved_fields(dict(on="one:0,2"), {}, args=SimpleNamespace(on="one:cpu"))
        self.assertEqual((v["on"], s["on"]), ("one:cpu", "cli"))
        for args in (
            ["--bind", "MODEL=nonexistent"],
            ["--bind", "TOKEN=demo"],
            ["--on", "one:1"],
            ["--arg=--api-key=sample"],
            ["--arg=--token"],
            ["--include", "../oops"],
        ):
            with self.assertRaises(worker.Problem):
                self.config("apply", *args)
        self.assertNotIn("sample", profiles.overlay(self.p).read_text())

    def test_draft_no_file_changes(self):
        d = profiles.draft("train.py")
        profiles.update(d, dict(args=["--x", "one word"], launcher="python", on="one:cpu"))
        with patch.object(project, "work", return_value=self.cfg):
            argv = project.resolve("train.py", ["--literal", "$HOME"], d)[2]
        self.assertEqual(argv, ["train.py", "--x", "one word", "--literal", "$HOME"])
        self.assertFalse(profiles.overlay(self.p).exists())

    def test_quick_decisions(self):
        for decision, submit in [("", False), ("2", False), ("1", True), ("0", False)]:
            with self.subTest(decision=decision):
                self.config("reset")
                a = cli.parser().parse_args(
                    ["run", "train.py", "--key", "request", "--wait", "--busy", "fail"]
                )
                a.extra = ["a b", "--json", "$HOME"]
                with patch(
                    "builtins.input", side_effect=["1", "1", "1", "1", "1", decision]
                ), patch("builtins.print"), patch.dict(os.environ, TERM="dumb"), patch(
                    "cli.interactive", return_value=True
                ), patch.object(
                    cli, "work"
                ), patch.object(
                    cli, "submit", side_effect=[worker.Problem("TARGET", "missing"), {"id": 12}]
                ) as mock:
                    out = cli.submit_run(a)
                self.assertEqual(mock.call_count, 1 + int(submit))
                self.assertEqual(bool(out), submit)
                self.assertEqual(
                    (a.extra, a.key, a.wait, a.busy),
                    (["a b", "--json", "$HOME"], "request", True, "fail"),
                )
                self.assertEqual(self.config("get", "on")["value"], "one:cpu")

    def test_no_prompt_without_tty(self):
        for args in (["init", "--json"], ["config", "--json"], ["init", "--no-input", "--json"]):
            p = subprocess.run(
                [sys.executable, "-IB", str(SRC / "cli.py"), *args],
                capture_output=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
                env=dict(os.environ, GPUJOB_CONFIG=str(self.cfg)),
            )
            self.assertTrue(json.loads(p.stdout)["ok"])
        self.assertFalse(list(self.cfg.iterdir()))

    def test_quick_failure_and_receipt_check(self):
        from io import StringIO

        for records in ([], [{"id": 17}]):
            a = SimpleNamespace(entry="train.py", key="repeat")
            with patch("cli.interactive", return_value=True), patch(
                "project_menu.quick_setup", return_value=profiles.state(self.p)["revision"]
            ), patch(
                "cli.submit",
                side_effect=[worker.Problem("TARGET", "missing"), OSError("interrupted")],
            ) as send, patch(
                "cli.rows", return_value=records
            ) as lookup, patch(
                "sys.stderr", new_callable=StringIO
            ) as err:
                with self.assertRaises(OSError):
                    cli.submit_run(a)
                lookup.assert_called_once_with("request=?", ("repeat",))
                self.assertEqual(send.call_count, 2)
                self.assertEqual("17" in err.getvalue(), bool(records))

    def test_return_to_draft_then_interrupt(self):
        a = cli.parser().parse_args(["run", "train.py"])
        a.extra = []
        with patch(
            "builtins.input",
            side_effect=["1", "1", "1", "1", "1", "3", "4", "30m", KeyboardInterrupt],
        ), patch("builtins.print"), patch.dict(os.environ, TERM="dumb"), patch(
            "cli.interactive", return_value=True
        ), patch(
            "cli.submit", side_effect=worker.Problem("TARGET", "missing")
        ) as send:
            self.assertIsNone(cli.submit_run(a))
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.config("get", "on")["value"], "one:cpu")
        self.assertEqual(self.config()["timeout"], 0)

    def test_partial_settings_do_not_pick_a_device(self):
        self.config("apply", "--timeout", "20m")
        self.assertEqual(self.config("get", "on")["value"], "ask")
