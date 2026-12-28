"""Build or install a Windows-native Sage tree, then test the actual installation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

CI = Path(__file__).resolve().parent
sys.path.insert(0, str(CI.parent / "windows"))
from sage_version import source_info, default_runtime, write_json, RUNTIME_RECORD


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def execute(script, *args, output=None):
    cmd = [sys.executable, "-B", "-X", "utf8", script, *args]
    print("+", subprocess.list2cmdline(cmd), flush=True)
    if output:
        result = subprocess.run(cmd, check=True, stdout=subprocess.PIPE)
        write_json(output, json.loads(result.stdout))
    else:
        subprocess.run(cmd, check=True)


def inspect_source(source, reports):
    reports.mkdir(parents=True, exist_ok=True)
    execute(CI / "license_audit.py", output=reports / "licenses.json")
    failed = []
    for name in ("extensions", "dependencies"):
        try:
            execute(CI / f"{name}.py", "--source", source, "--out", reports / f"{name}.json")
        except subprocess.CalledProcessError:
            failed.append(name)
    if failed:
        raise RuntimeError(f"Manual review needed for {', '.join(failed)}. Check {reports}.")


def verify_marker(source, runtime, report, plan):
    marker = json.loads((runtime / RUNTIME_RECORD).read_bytes())
    count = len(json.loads(plan.read_bytes())["modules"])
    if (not count or marker.get("scope") != "all-sage-extensions" or marker.get("source") != source_info(source)
            or marker.get("report_sha256") != sha256(report) or marker.get("sage_extensions") != count):
        raise ValueError("Installed extension metadata disagrees with the current source, plan or build")


def verify(source, runtime, work, reports):
    report = work / "full-build.json"
    verify_marker(source, runtime, report, reports / "extensions.json")
    args = ["--source", source, "--runtime", runtime]
    execute(CI / "extensions.py", *args, "--build-manifest", report, "--out", reports / "installed.json")
    execute(CI / "dependencies.py", *args, "--out", reports / "resolved.json")
    execute(CI / "check_ecl_ctrl.py", runtime)
    execute(CI / "test_runtime.py", *args, "--out", reports / "tests")


def build(root, jobs, offline, overlay):
    source, work, reports = root / "sage", root / "work", root / "reports"
    win = source / "windows"
    runtime = default_runtime(source)
    plan = reports / "extensions.json"
    if runtime.exists() or (work / "native-build.json").exists() or (work / "full-build.json").exists():
        raise FileExistsError("Choose a fresh build root. Existing installations and build records are preserved.")
    if overlay is not None and not overlay.is_file():
        raise FileNotFoundError(overlay)
    inspect_source(source, reports)
    opt = ["--offline"] if offline else []
    paths = ["--source", source, "--work", work]
    native = [*paths, "--runtime", runtime]
    execute(CI / "fetch.py", *paths, *opt, *(["--bootstrap-only"] if overlay else []))
    execute(win / "check_cache.py", "--work", work)
    execute(win / "prepare_runtime.py", "--archive", work / "native.7z",
            "--toolchain", work / "ucrt/ucrt64", "--dest", runtime, "--offline")
    execute(win / "compile_native.py", *native, "--jobs", str(jobs), "--offline", "--fresh")
    execute(win / "install.py", *native, "--offline")
    if overlay is None:
        execute(CI / "devheaders.py", "--work", work, "--runtime", runtime, *opt)
        execute(CI / "license_audit.py", "--work", work, "--headers", work / "fullcc/full-deps/cache",
                output=reports / "licenses.json")
        execute(CI / "compile_all.py", *native, "--plan", plan, "--jobs", str(jobs))
    else:
        execute(CI / "overlay.py", "install", *native, "--plan", plan, "--archive", overlay)
    verify(source, runtime, work, reports)
    print(f"Verified Windows installation in {runtime}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Directory containing the patched sage tree")
    parser.add_argument("--jobs", type=int, choices=range(1, 33), default=4)
    parser.add_argument("--offline", action="store_true", help="Require pre-populated verified input archives")
    parser.add_argument("--overlay", type=Path, help="Install a matching verified Windows extension archive")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Use Windows x64 and a 64-bit build Python")
    root = args.root.resolve()
    if not str(root).isascii():
        parser.error(r"Use an ASCII build path such as D:\SageBuild. The native tools require it.")
    # MinGW's assembler may fail to open temporary objects under a localized
    # user profile even when the checkout itself has an ASCII path.
    with tempfile.TemporaryDirectory(dir=root, prefix="tmp-") as temp:
        os.environ.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0",
                          TMPDIR=temp, TEMP=temp, TMP=temp)
        build(root, args.jobs, args.offline, args.overlay and args.overlay.resolve(strict=True))


if __name__ == "__main__":
    main()
