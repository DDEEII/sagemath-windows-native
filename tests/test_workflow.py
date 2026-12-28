"""Run the actual Windows packaging step and capture the process arguments."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH and shutil.which("python"), "Requires pwsh and python on PATH")
class WorkflowPackagingTests(unittest.TestCase):
    def test_powershell_argv(self):
        workflow = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Bundle only the reviewed release assets", 1)[1]
        script = textwrap.dedent(step.split("        run: |\n", 1)[1].split("\n      - ", 1)[0])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "ci").mkdir()
            (path / "ci/package.py").write_text(
                "import json,sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="ascii")
            root = str(path / "build with spaces")
            for mode in ("source", "build", "publish", "auto", "check", "invalid"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=path, env=dict(os.environ, MODE=mode, ROOT=root),
                        capture_output=True, timeout=30)
                    if mode in ("check", "invalid"):
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(result.stdout.strip(), b"")
                        continue
                    self.assertEqual(result.returncode, 0, result.stderr)
                    expected = ["--root", root, "--assets", root + "/assets"]
                    if mode != "source":
                        expected.append("--overlay")
                    self.assertEqual(json.loads(result.stdout), expected)
