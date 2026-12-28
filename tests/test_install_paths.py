"""Verify Windows installation path checks without downloading any files."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci import build, package


class InstallationPaths(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def run_builder(self, root):
        args = ["build.py", "--root", str(root)]
        with patch.object(sys, "platform", "win32"), patch.object(sys, "argv", args):
            build.main()

    def test_build_rejects_non_ascii_before_fetch(self):
        root = self.root / "安装" / "SageBuild"
        with patch.object(build, "build") as run, redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self.run_builder(root)
            self.assertIn("ASCII build path", err.getvalue())
            run.assert_not_called()
        self.assertFalse(root.exists())

    def test_build_uses_private_temp_under_ascii_root_with_spaces(self):
        if not str(self.root).isascii():
            self.skipTest("Test needs an ASCII workspace")
        root = self.root / "Sage Build"
        root.mkdir()
        keys = ("TEMP", "TMP", "TMPDIR")

        def verify(*args):
            temp = Path(os.environ["TEMP"])
            self.assertTrue(temp.is_dir())
            self.assertEqual(temp.parent, root)
            self.assertTrue(all(Path(os.environ[k]) == temp for k in keys))

        with patch.dict(os.environ, dict.fromkeys(keys, str(self.root / "临时目录"))), \
                patch.object(build, "build", side_effect=verify) as run:
            self.run_builder(root)
            run.assert_called_once_with(root, 4, False, None)
        self.assertEqual(list(root.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell required")
    def test_release_installer_checks_resolved_path_before_prerequisites(self):
        name = "Install-SageMath.ps1"
        (self.root / "port").mkdir()
        shutil.copyfile(ROOT / name, self.root / "port" / name)
        with patch.dict(os.environ, GITHUB_REPOSITORY="fixture/windows"):
            package.installer(self.root, self.root, "11.0", "a" * 64, "b" * 64)
        cases = [("安装\\SageBuild", b"ASCII build path")]
        if str(self.root).isascii():
            (self.root / "Sage Build").mkdir()
            (self.root / "Sage Build" / "keep").touch()
            cases.append(("Sage Build", b"Use a new or empty destination"))
        for shell in ("powershell.exe", "pwsh.exe"):
            if not shutil.which(shell):
                continue
            for dest, message in cases:
                with self.subTest(shell=shell, dest=dest):
                    result = subprocess.run(
                        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                         "-File", self.root / name, "-Destination", dest,
                         "-Python", self.root / "missing-python.exe"],
                        cwd=self.root, capture_output=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertFalse((self.root / dest / "downloads").exists())
