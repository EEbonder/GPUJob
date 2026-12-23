"""Settings in isolated roots. No SSH credentials, network access or GPU required."""
import contextlib
import json
import os
from pathlib import Path as P
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC = P(__file__).resolve().parents[1] / "src/gpujob"
sys.path.insert(0, str(SRC))
import config as c
import preferences as prefs
from messages import TEXT, tr
from terminal import chunks, clean, Menu, Back
from worker import Problem


class Settings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = P(temp.name)
        self.root = self.base / "example"
        self.root.mkdir()
        self.enterContext(contextlib.chdir(self.root))
        self.cfg = self.base / "config"
        self.enterContext(patch.object(c, "CFG", self.cfg))

    def cli(self, *args, code=0):
        r = subprocess.run(
            [sys.executable, "-IB", str(SRC / "cli.py"), *args, "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            text=True,
            env=dict(os.environ, GPUJOB_CONFIG=str(self.cfg), CI="true"),
        )
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        self.assertNotIn("\x1b", r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_empty_read_and_loading(self):
        self.assertIsNone(self.cli("config")["data"]["project"])
        self.assertFalse(self.cfg.exists())
        with patch.dict(sys.modules, {"tui": None, "curses": None, "terminal": None}):
            self.assertEqual(prefs.summary()["nodes"], [])
            import cli

            self.assertEqual(
                cli.parser().parse_args(["project", "add", "demo", "--config", "a.toml"]).config,
                "a.toml",
            )

    def test_no_project_and_explicit_choice(self):
        self.cli("config", "set", "vars.MKL_NUM_THREADS", "2", code=2)
        self.cli("config", "set", "vars.MKL_NUM_THREADS", "2", "--project", ".")
        self.assertEqual(prefs.summary()["vars"], dict(MKL_NUM_THREADS="2"))
        with contextlib.chdir(self.base):
            self.assertEqual(prefs.summary()["vars"], {})

    def test_language(self):
        for key, pair in TEXT.items():
            self.assertEqual(len(pair), 2)
            self.assertTrue(all(pair))
            self.assertEqual(pair[0].count("{}"), pair[1].count("{}"), key)
        self.assertEqual(tr("en", "not-a-key"), "not-a-key")
        with patch.dict(os.environ, {"LANG": "zh_CN.UTF-8"}, clear=True):
            self.assertEqual(prefs.language("auto"), "zh-CN")
            self.assertEqual(prefs.language("en"), "en")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(prefs.language("auto"), "en")

    def test_precedence_and_zero(self):
        data = {
            "on_busy": "fail",
            "timeout": 12,
            "projects": {str(self.root): {"vars": {"A": "", "B": "literal"}}},
        }
        profile = dict(vars={"A": "inherited", "C": "project"}, timeout=0)
        v = prefs.effective(
            data, self.root, profile, dict(vars={"B": "entry"}, on_busy="queue"), "fail"
        )
        self.assertEqual(v["vars"], dict(A="", B="entry", C="project"))
        self.assertEqual(v["sources"]["on_busy"], "cli")
        self.assertEqual(v["timeout"], 0)
        self.assertEqual(v["sources"]["timeout"], "project")
        for key, val in (("on_busy", False), ("timeout", False), ("timeout", "0"), ("timeout", -1)):
            with self.assertRaises(Problem):
                prefs.effective(data, self.root, {key: val})

    def test_cli_overrides_are_private(self):
        source = self.root / "gpujob.toml"
        data = '[vars]\nOMP_NUM_THREADS="8"\n[resources]\nIMAGES="set"\n'
        source.write_text(data)
        prefs.change("vars.OMP_NUM_THREADS", "4", replace=True)
        self.assertEqual(prefs.summary()["vars"]["OMP_NUM_THREADS"], "4")
        with self.assertRaises(Problem):
            prefs.change("vars.IMAGES", "collision")
        prefs.change("vars.OMP_NUM_THREADS", None)
        self.assertEqual(prefs.summary()["vars"]["OMP_NUM_THREADS"], "8")
        self.assertEqual(source.read_text(), data)

    def test_secret_and_control_rejection(self):
        for k in (
            "TOKENIZERS_PARALLELISM",
            "CUDA_VISIBLE_DEVICES",
            "MASTER_PORT",
            "RANK",
            "LD_PRELOAD",
            "GPUJOB_ID",
            "PYTHONPATH",
            "ENV",
            "lower",
        ):
            with self.subTest(k=k), self.assertRaises(Problem):
                prefs.variable(k, "anything")
        for v in (
            "Bearer dummy",
            "token=anything",
            "x\x1b[2J",
            "https://user:" + "pwd" + "@example.org/",
        ):
            with self.assertRaises(Problem):
                prefs.variable("NOTE", v)
        (self.root / "gpujob.toml").write_text('[vars]\nAPI_KEY="xTESTx"\n')
        result = self.cli("config")
        self.assertNotIn("xTESTx", str(result))
        self.assertIsNone(result["data"]["vars"]["API_KEY"])

    def test_atomic_update_and_conflict(self):
        prefs.change("language", "en")
        path = self.cfg / "preferences.toml"
        path.write_text(path.read_text() + 'unknown = "keep"\n')
        path.chmod(0o640)
        before = prefs.summary()
        prefs.change("on_busy", "fail")
        prefs.change("timeout", "30", expected=before)
        self.assertEqual(prefs.load()["unknown"], "keep")
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        with self.assertRaises(Problem):
            prefs.change("on_busy", "queue", expected=before)
        previous = path.read_bytes()
        with patch.object(os, "replace", side_effect=OSError("injected")), self.assertRaises(
            OSError
        ):
            prefs.change("timeout", "10")
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(list(self.cfg.glob(".draft-*")))

    def test_damaged_config_preserved(self):
        self.cfg.mkdir()
        path = self.cfg / "preferences.toml"
        path.write_text("[bad\n")
        with self.assertRaisesRegex(Problem, "preferences.toml"):
            prefs.change("language", "en")
        self.assertEqual(path.read_text(), "[bad\n")

    def test_preview_and_no_input(self):
        for flag in [[], ["--no-input"]]:
            result = subprocess.run(
                [sys.executable, "-IB", str(SRC / "cli.py"), "config", *flag],
                input="",
                text=True,
                capture_output=True,
                env=dict(os.environ, GPUJOB_CONFIG=str(self.cfg)),
                timeout=10,
            )
            self.assertEqual(json.loads(result.stdout)["nodes"], [])
            self.assertFalse(self.cfg.exists())

    def test_width_and_no_match(self):
        self.assertEqual(list(chunks("中a文", 3)), ["中a", "文"])
        self.assertNotIn("\x1b", clean("a\x1b[1m"))
        menu = Menu()
        with patch("builtins.print"), patch(
            "builtins.input", side_effect=["/qq", "1", "0", "0"]
        ), self.assertRaises(Back):
            menu.choose("menu", [("wrong", "test")], search=True)

    def test_stale_mapping_and_ssh_reply(self):
        import mappings
        import cluster

        node = dict(name="peer", ssh="lab", volume={"host": "node"})
        with patch.object(c, "settings", return_value=dict(local="host")), patch.object(
            c, "nodes", return_value={"host": {}, "peer": node}
        ), patch.object(c, "rpc", return_value=dict(path="/other")):
            self.cfg.mkdir()
            with self.assertRaises(Problem) as err:
                mappings.add(
                    "demo",
                    "/share/source",
                    ["peer:/share/peer"],
                    expected={"peer": {"path": "/old"}},
                )
            self.assertEqual(err.exception.code, "CONFLICT")
        with patch.object(c, "settings", return_value=dict(cluster="test")), patch.object(
            c, "nodes", return_value={}
        ), patch.object(
            c, "transport", side_effect=[Problem("LINK", "reply lost"), dict(volume=node["volume"])]
        ) as rpc:
            c.provision("peer", "lab", "/scratch/isolated")
            self.assertEqual(rpc.call_count, 2)
            self.assertEqual(rpc.call_args.args[0][-1], "check")
        with patch.object(c, "nodes", return_value={"peer": node}), patch.object(
            cluster, "active", return_value=[1]
        ):
            with self.assertRaises(Problem) as err:
                cluster.remove("peer")
            self.assertEqual(err.exception.code, "BUSY")

    def test_keyboard_language_then_exit(self):
        import pty, termios, select, time, fcntl, struct, shutil

        if not shutil.which("infocmp") or subprocess.call(
            ["infocmp", "xterm"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ):
            self.skipTest("xterm database not available")
        try:
            import curses
        except ImportError:
            self.skipTest("curses is optional")
        self.assertTrue(curses)
        master, slave = pty.openpty()
        self.addCleanup(os.close, slave)
        self.addCleanup(os.close, master)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        prior = termios.tcgetattr(slave)
        env = dict(
            os.environ,
            TERM="xterm",
            LC_ALL="C.UTF-8",
            NO_COLOR="1",
            GPUJOB_CONFIG=str(self.cfg),
            CI="",
            GPUJOB_NONINTERACTIVE="",
        )
        proc = subprocess.Popen(
            [sys.executable, "-IB", str(SRC / "cli.py"), "config"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
        )

        def expect(piece):
            data = b""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.15)[0]:
                    data += os.read(master, 8192)
                    if piece.encode() in data:
                        return
            self.fail("missing terminal event " + piece)

        try:
            expect("Language /")
            os.write(master, b"\r")
            expect("Automatic")
            os.write(master, b"\x1b[B\r")
            expect("已保存")
            os.write(master, b"\rq")
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertEqual(termios.tcgetattr(slave), prior)
            self.assertEqual(prefs.load()["language"], "zh-CN")
            self.assertFalse((self.cfg / "settings.toml").exists())
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
