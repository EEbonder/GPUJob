"""Native resolution uses only disposable files or in-memory probes."""
import argparse
from pathlib import Path as P
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "src/gpujob"))
import cli
import config
import envscan
import requirements
import selection
import worker as w


class Native(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = P(tmp.name)
        self.x = dict(
            exe="/usr/bin/python3",
            arch="aarch64",
            python="3.11.1",
            modules=[],
            torch_cuda="12.4",
            packages={"torch": "2.5.1"},
            fingerprint="src",
        )
        self.contract = requirements.analyze(self.d, None, {"requires": ["torch"]}, "python")
        self.n = dict(name="lab", volume={"marker": "token", "work": str(self.d / "work")})
        self.f = dict(
            root=str(self.d),
            contract=self.contract,
            origin="default",
            source=self.x,
            aliases={},
            entry="job.py",
            requested=None,
            strict=False,
            mode="auto",
            project_hash="a",
            entry_hash="b",
        )
        for m in [
            patch.object(config, "CFG", self.d),
            patch.object(config, "settings", return_value={"local": "other"}),
        ]:
            m.start()
            self.addCleanup(m.stop)

    def test_module_entry(self):
        self.assertIn(
            "torch",
            requirements.analyze(self.d, None, {}, "python", "torch.distributed.run")["needs"],
        )
        (self.d / "run.py").write_text("import sklearn\n")
        contract = requirements.analyze(self.d, None, {}, "python", "run")
        self.assertEqual(set(contract["needs"]), {"scikit-learn"})

    def test_wrong_program(self):
        with self.assertRaises(w.Problem) as ex:
            envscan.inspect_path("/bin/true", True)
        self.assertEqual(ex.exception.code, "ENV_BROKEN")

    def test_inventory_keeps_static_and_verified_separate(self):
        item = dict(path=self.x["exe"], trusted=True, identity="original", validated=False)
        selection.record_probe(
            self.n, dict(verified_at=1.0, target=dict(self.x, identity="original"))
        )
        with patch.object(selection, "catalog", return_value=dict(items=[item])):
            row = selection.inventory(self.n)["items"][0]
            self.assertEqual(row["last_probe"]["verified_at"], 1.0)
            self.assertFalse(row["validated"])
            item.pop("last_probe")
            item["identity"] = "replacement"
            self.assertNotIn("last_probe", selection.inventory(self.n)["items"][0])

    def test_isolated_probe(self):
        with patch.object(envscan.subprocess, "run", wraps=envscan.subprocess.run) as run:
            x = envscan.probe("/usr/bin/python3", ["torch"])
            self.assertIn("-IBS", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], "")
            self.assertIn("fingerprint", x)

    def test_no_execution(self):
        p = self.d / "one/bin/python"
        p.parent.mkdir(parents=True)
        p.write_text("#!/bin/sh\nexit 2")
        p.chmod(0o700)
        with patch.object(envscan.subprocess, "run", side_effect=AssertionError("static only")):
            obj = envscan.catalog(self.d, dict(roots=[str(self.d)]))
            row = next(x for x in obj["items"] if x["name"] == "one")
            self.assertFalse(row["trusted"])
            self.assertEqual(row["status"], "ENV_BROKEN")

    def test_unexecutable(self):
        p = self.d / "python"
        p.touch()
        with self.assertRaises(w.Problem) as ex:
            envscan.probe(str(p), [])
        self.assertEqual(ex.exception.code, "ENV_PERMISSION_DENIED")

    def test_pth(self):
        site = self.d / "site"
        site.mkdir()
        dep = self.d / "dependencies"
        dep.mkdir()
        (site / "path.pth").write_text("import sys;sys.exit(7)\n" + str(dep) + "\n")
        self.assertEqual(envscan.sites([site]), [site, dep])

    def test_hints_without_executing(self):
        (self.d / "job.py").write_text("import sys,local\nraise AssertionError('do not run')\n")
        (self.d / "local.py").write_text("from PIL import Image\n")
        (self.d / "pyproject.toml").write_text(
            '[project]\nrequires-python=">=3.9"\ndependencies=["torch>=2,<3"]'
        )
        obj = requirements.analyze(self.d, "job.py", {}, "python")
        self.assertEqual(obj["needs"], dict(torch=">=2,<3", pillow="", python=">=3.9"))
        self.assertFalse(requirements.satisfies("3.1", ">=2,<3"))

    def test_range_and_lock(self):
        (self.d / "environment.yml").write_text(
            "dependencies:\n  - python>=3.9\n  - pip:\n    - torch>=2.4,<3\n"
        )
        (self.d / "uv.lock").write_text("# not parsed\n")
        t = requirements.analyze(self.d, None, {}, "python")
        self.assertEqual(t["needs"]["torch"], ">=2.4,<3")
        self.assertTrue(t["notes"])

    def test_same_arch_unnecessary(self):
        y = dict(self.x, arch="x86_64")
        v = requirements.assess(self.x, y, self.contract, True)
        self.assertTrue(v["platform_changed"])
        self.assertEqual(v["level"], "EXACT")

    def test_strict_drift(self):
        y = dict(self.x, packages={"torch": "2.7"})
        self.assertEqual(requirements.assess(self.x, y, self.contract, False)["level"], "PARTIAL")
        self.assertEqual(
            requirements.assess(self.x, y, self.contract, True)["level"], "INCOMPATIBLE"
        )

    def test_name_collision(self):
        rows = [dict(name="red", path="/opt/red/bin/python", trusted=True, origin="root")]
        with patch.object(selection, "catalog", return_value=dict(items=rows)):
            f = dict(self.f, requested="red", aliases={"red": {"lab": "/opt/blue/bin/python"}})
            with self.assertRaises(w.Problem) as err:
                selection.choose(self.n, f)
            self.assertEqual(err.exception.code, "ENV_AMBIGUOUS")
            self.assertEqual(len(err.exception.details["candidates"]), 2)
            self.assertIn("blue", selection.choose(self.n, dict(f, requested="alias:red"))[0])
            self.assertIn("red", selection.choose(self.n, dict(f, requested="name:red"))[0])

    def test_stale_choice(self):
        ctx = dict(probe_keys=["torch"], ready=True, python="/opt/python", fingerprint="old")
        selection.remember(self.n, self.f, ctx, "entry")
        with self.assertRaises(w.Problem) as err:
            selection.choose(self.n, dict(self.f, entry_hash="other"))
        self.assertEqual(err.exception.code, "ENV_CHANGED")
        self.assertIsNone(selection.priority(dict(self.f, entry="eval.py"), self.n)[0])

    def test_queued_change(self):
        bind = dict(
            path="/opt/python",
            fingerprint="old",
            node=w.digest(self.n["volume"]),
            reason="command",
            authorized=True,
        )
        with patch.object(config, "rpc", return_value=self.x):
            with self.assertRaises(w.Problem) as err:
                selection.native(self.n, dict(self.f, bound={"lab": bind}))
            self.assertEqual(err.exception.code, "ENV_CHANGED")

    def test_no_automatic_fallback(self):
        with patch.object(config, "rpc", side_effect=w.Problem("ENV_NOT_FOUND", "missing")) as rpc:
            with self.assertRaises(w.Problem) as err:
                selection.native(self.n, dict(self.f, requested="/lost/bin/python"))
            self.assertEqual(err.exception.code, "ENV_NOT_FOUND")
            self.assertEqual(rpc.call_count, 1)

    def test_json_does_not_prompt(self):
        args = cli.parser().parse_args(["run", "foo.py", "--on", "lab:cpu"])
        args.json = True
        args.extra = []
        ex = w.Problem("ENV_AMBIGUOUS", "choose")
        ex.details = dict(requires_choice=True)
        with patch.object(cli, "work"), patch.object(cli, "CFG", self.d), patch.object(
            cli, "submit", side_effect=ex
        ), patch("builtins.input", side_effect=AssertionError()):
            with self.assertRaises(w.Problem):
                cli.run_cli(args)

    def test_hidden_system_source_never_weakens_target_or_strict_mode(self):
        import environments

        args = cli.parser().parse_args(["plan", "script.py", "--on", "lab:cpu"])
        denied = w.Problem("ENV_PERMISSION_DENIED", "owner hidden")
        with patch.object(
            environments, "activation", return_value=(envscan.SYSTEM, "default")
        ), patch.object(envscan, "probe", side_effect=denied):
            f = environments.freeze(self.d, args, None, {})
            self.assertEqual(f["source"]["error"], "owner hidden")
            with patch.object(config, "rpc", side_effect=denied):
                with self.assertRaises(w.Problem) as e:
                    selection.native(self.n, f)
                self.assertEqual(e.exception.code, "ENV_PERMISSION_DENIED")
            args.strict_env = True
            with self.assertRaises(w.Problem):
                environments.freeze(self.d, args, None, {})
        args.strict_env = False
        with patch.object(
            environments, "activation", return_value=("/missing/python", "VIRTUAL_ENV")
        ), patch.object(envscan, "probe", side_effect=denied):
            with self.assertRaises(w.Problem):
                environments.freeze(self.d, args, None, {})

    def test_legacy_list(self):
        args = argparse.Namespace(cmd="env", op="list", name=None)
        with patch.object(cli, "work"), patch.object(
            cli, "registry", return_value={"original": {}}
        ):
            self.assertEqual(cli.run_cli(args), {"original": {}})
