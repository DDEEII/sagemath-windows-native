"""Verify bundled entry points, including priority over an older user kernel."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


root = Path(sys.prefix).resolve()
bindir = root / "bin"
data = root / "share/jupyter/kernels/sagemath"


def run(env, program, *args):
    p = subprocess.run([bindir / (program + ".exe"), *args], timeout=80, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
    assert p.returncode == 0, (program, p.returncode, p.stdout, p.stderr)
    print(program, (p.stdout + p.stderr).strip()[:110], flush=True)
    return p.stdout + p.stderr


with tempfile.TemporaryDirectory(prefix="old-jupyter-") as d:
    fake = Path(d) / "kernels/sagemath"
    fake.mkdir(parents=True)
    (fake / "kernel.json").write_text(json.dumps(
        {"argv": ["obsolete.exe", "{connection_file}"], "display_name": "old", "language": "sage"}
    ))
    env = dict(os.environ, JUPYTER_DATA_DIR=d)
    env.pop("JUPYTER_PATH", None)
    env.pop("JUPYTER_PREFER_ENV_PATH", None)
    assert "3.2.4" in run(env, "cython", "--version")
    assert "python 3.14" in run(env, "pip3", "--version").lower()
    assert "pytest" in run(env, "pytest", "--version")
    assert "9." in run(env, "ipython", "--version")
    specs = json.loads(run(env, "jupyter", "kernelspec", "list", "--json"))
    assert Path(specs["kernelspecs"]["sagemath"]["resource_dir"]).samefile(data)
    print("Portable console entry points and kernel priority OK")
