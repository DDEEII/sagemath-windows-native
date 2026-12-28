"""Verify an installed Sage runtime on Windows, using a separate host Python.

python ci/test_runtime.py --source patched-sage --runtime runtime --out reports

Only the report directory and disposable test profiles receive output. A run
succeeds only when every stage exits normally and its evidence is complete.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from xml.etree import ElementTree


ACCEPT = set("""
    exact symbolic maxima_integral equations real_intervals linear_algebra
    matrix_mod2 matrix_gf2e gap plot singular polynomial_hash pari graphs
    linear_program numpy_scipy
""".split())
REGRESS = set("""
    check_cvxpy jupyterlab notebook smoke test_cvxpy_backend test_cython_windows
    test_entrypoints test_example_notebook test_gap_timer test_generators
    test_gp_launcher test_graphs test_llp64 test_map_reduce test_maxima_paths
    test_meataxe test_minpoly test_optional test_parallel test_pari_errors
    test_pari_mpfr test_plural_hash test_polynomial_hash test_primary_decomposition
    test_scip test_shortg test_singular_cli test_singular_links test_singular_maps
    test_singular_tasks test_spawn verify_launcher
""".split())
STAGES = ("version", "metadata", "regression", "accept", "imports", "pe-audit",
          "doctest-functional", "doctest-cython", "doctest-pytest")
DOCS = (
    "misc/functional.py", "calculus/functional.py", "categories/sets_cat.py",
    "graphs/generators/basic.py", "matrix/special.py", "rings/continued_fraction.py",
)

# Run inside the target interpreter. Use its packaging module for PEP 440
# normalization, e.g. Sage 11.1.beta0 installs as 11.1b0+windows.ucrt64.
PROBE = """
import importlib.metadata as md
import json, platform, struct, sys
from pathlib import Path
from packaging.version import Version
import sage.config, sage.version
root = Path(sys.argv[1]).resolve()
expected = sys.argv[2]
distributions = list(md.distributions(name="sagemath"))
assert len(distributions) == 1, [str(d.locate_file("")) for d in distributions]
dist = distributions[0]
for path in [sys.prefix, sys.executable, sage.version.__file__, sage.config.__file__, dist.locate_file("")]:
    assert Path(path).resolve().is_relative_to(root), path
assert sys.platform == 'win32' and struct.calcsize('P') == 8
assert platform.machine().lower() in ('amd64','x86_64')
if not __debug__:
    raise RuntimeError("The runtime has disabled test assertions")
assert sys.flags.no_user_site and sys.flags.dont_write_bytecode
assert sage.version.version == sage.config.VERSION == expected, (sage.version.version, sage.config.VERSION, expected)
assert dist.version in (Version(expected).public, Version(expected).public + "+windows.ucrt64"), (dist.version, expected)
print(json.dumps(dict(version=expected, distribution=dist.version, python=platform.python_version(), machine=platform.machine())))
"""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def validate_identity(source, runtime, version, info):
    check(info["version"] == version, "Incorrect Sage version")
    installed, = runtime.glob("lib/python*/site-packages/sage/version.py")
    original = (source / "src/sage/version.py").read_bytes()
    check(original == installed.read_bytes(), "Installed version.py differs from source")
    marker = runtime / "share/sage/windows-build.json"
    if marker.is_file():
        build = json.loads(marker.read_bytes())
        check(build["schema_version"] == 1 and build["scope"] in ("incremental", "all-sage-extensions"),
              "Unknown Windows build record")
        identity = build["source"]
        check(identity["sage_version"] == version and identity["distribution_version"] == info["distribution"]
              and info["distribution"].endswith("+windows.ucrt64"),
              "Windows build identity disagrees with installed distribution")
        check(identity["version_py_sha256"] == hashlib.sha256(original).hexdigest(),
              "Windows build version hash mismatch")
        info["scope"] = build["scope"]
        if build["scope"] == "all-sage-extensions":
            count = len(list(installed.parent.rglob("*.pyd")))
            check(count > 0 and build["sage_extensions"] == count, "Build extension count mismatch")
    else:
        check("+" not in info["distribution"], "Missing Windows build record")
    return info


def clean_env(home):
    """Keep CI secrets, compiler settings and the user's Python off the test PATH."""
    keep = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "OS", "PATHEXT", "COMSPEC",
            "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "COMPUTERNAME", "USERNAME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    system = Path(os.environ["SystemRoot"])
    env.update(PATH=os.pathsep.join(map(str, (system / "System32", system))),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1",
               PYTHONUNBUFFERED="1", PYTHONFAULTHANDLER="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               SAGE_NUM_THREADS="2", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", BLIS_NUM_THREADS="1", MPLBACKEND="Agg")
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "DOT_SAGE",
                "MAXIMA_USERDIR", "MPLCONFIGDIR", "IPYTHONDIR", "XDG_CACHE_HOME",
                "JUPYTER_CONFIG_DIR", "JUPYTER_DATA_DIR", "JUPYTER_RUNTIME_DIR"):
        path = home / ("home" if key == "USERPROFILE" else key.lower())
        path.mkdir(parents=True, exist_ok=True)
        env[key] = path.as_posix() if key == "MAXIMA_USERDIR" else str(path)
    return env


def stop_tree(proc):
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run([Path(os.environ["SystemRoot"]) / "System32/taskkill.exe",
                            "/PID", str(proc.pid), "/T", "/F"], timeout=15,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=15)


def run_stage(name, command, timeout, work, out, validate):
    log = out / (name + ".log")
    row = dict(name=name, log=log.name, status="failed", exit_code=None, timeout_seconds=timeout)
    start = time.monotonic()
    try:
        wd = work / name
        env = clean_env(wd)
        with log.open("wb") as stream:
            proc = subprocess.Popen(command, cwd=wd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=stream, stderr=subprocess.STDOUT)
            try:
                row["exit_code"] = proc.wait(timeout=timeout)
            except BaseException as exc:
                if isinstance(exc, subprocess.TimeoutExpired):
                    row.update(status="timeout", error=f"Exceeded {timeout}s")
                stop_tree(proc)
                row["exit_code"] = proc.returncode
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
        if row["status"] != "timeout":
            check(row["exit_code"] == 0, f"Process exited with {row['exit_code']}")
            row["result"] = validate(log.read_text(encoding="utf-8", errors="replace"))
            row["status"] = "passed"
    except Exception as exc:
        row["error"] = str(exc)
        with log.open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
    row["seconds"] = round(time.monotonic() - start, 2)
    return row


def extensions(runtime):
    """Return all installed Sage extensions, including package __init__ files."""
    for site in runtime.glob("lib/python*/site-packages"):
        for path in (site / "sage").rglob("*.pyd"):
            names = [*path.relative_to(site).parent.parts, path.name.split(".", 1)[0]]
            if names[-1] == "__init__":
                names.pop()
            yield path.relative_to(runtime).as_posix(), ".".join(names)


def validate_suite(name, data, version, runtime):
    """Treat incomplete reports and a zero exit with partial success as failures."""
    if name == "pe-audit":
        stats = data["summary"]
        check(data["mode"] == "all-files" and stats["pe_count"] == len(data["images"]) > 0,
              "Incomplete PE scan")
        for field in ("missing_dlls", "msys_or_cygwin", "parse_errors"):
            check(stats[field] == 0, f"{field}: {stats[field]}")
        for field in ("missing", "forbidden_imports", "errors"):
            check(not data[field], f"PE audit reported {field}")
        # Setuptools and pip ship launcher templates for multiple CPU types.
        # Debugpy ships explicit x86 attach helpers alongside the x64 ones.
        auxiliary = re.compile(
            r"lib/python\d+\.\d+/site-packages/(?:pip/_vendor/distlib/[tw](?:32|64-arm)\.exe"
            r"|setuptools/(?:gui|cli)(?:-32|-arm64)?\.exe"
            r"|debugpy/_vendored/pydevd/pydevd_attach_to_process/"
            r"(?:attach_x86\.dll|inject_dll_x86\.exe|run_code_on_dllmain_x86\.dll))")
        for file, image in data["images"].items():
            if image["machine"] != "x64":
                machine = "arm64" if file.endswith(("-arm.exe", "-arm64.exe")) else "x86"
                check(auxiliary.fullmatch(file) and image["machine"] == machine, f"Unexpected architecture: {file}")
        for file in ("sage.exe", "bin/sage.exe", "bin/python-utf8.exe", *dict(extensions(runtime))):
            check(file in data["images"], f"Missing PE image {file}")
        return stats
    check(data["total"] == data["passed"] > 0 and data["pending"] == data.get("failed", 0) == 0,
          f"Incomplete {name} report")
    if name == "imports":
        check(data["failed"] == data["abnormal_batches"] == 0 and not data["errors"],
              "Abnormal import batches")
        check(sum(b["size"] for b in data["batches"]) == data["total"], "Incomplete import batches")
        for b in data["batches"]:
            check(b["version"] == version and not b["timeout"] and b["exit_code"] == 0
                  and not b.get("abnormal"), f"Invalid import batch {b['id']}")
        expected = dict(extensions(runtime))
        rows = data["modules"]
        check(len(rows) == data["total"] == len(expected), "Import count mismatch")
        check({r["file"]: r["name"] for r in rows if r["step"] == "passed"} == expected,
              "Some native extensions were not successfully imported")
    else:
        check(name in ("accept", "regression"), f"Unexpected test suite: {name}")
        accept = name == "accept"
        rows = data["checks" if accept else "cases"]
        if accept:
            check(data["expected_version"] == version, "Incorrect acceptance version")
        key = "case" if accept else "test"
        names = {r[key] for r in rows}
        required = ACCEPT if accept else REGRESS
        check(len(rows) == len(names) == data["total"], "Duplicate or missing cases")
        check(required <= names, f"Missing cases: {sorted(required - names)}")
        for r in rows:
            ok = r["status"] == "passed" and r["version"] == version if accept else r["passed"] is True
            check(r["exit_code"] == 0 and ok, f"Failed case {r[key]}")
    return dict(passed=data["passed"], total=data["total"])


def doctest_count(text):
    counts = re.findall(r"\[(\d+) tests?,", text)
    check("All tests passed!" in text.splitlines() and len(counts) == 1 and int(counts[0]) > 0,
          "Missing successful Sage doctest summary")
    return {"passed": int(counts[0])}


def pytest_counts(path):
    cases = ElementTree.parse(path).findall(".//testcase")
    check(cases and all(all(c.find(tag) is None for tag in ("error", "failure", "skipped"))
                        for c in cases), "Empty or incomplete pytest results")
    modules = {c.get("classname") for c in cases}
    expected = {p.removesuffix(".py").replace("/", ".") for p in DOCS}
    check(modules == expected, f"Unexpected pytest collection, missing {sorted(expected - modules)}")
    return {"passed": len(cases)}


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def collect(name, work, out):
    """Copy only report data and logs, never Jupyter connection files or profiles."""
    report = work / (name + ".json")
    if report.is_file():
        shutil.copyfile(report, out / report.name)
    pattern = {"regression": "*/result.log", "accept": "accept-logs/*/log.txt",
               "imports": "imports-logs/*/console.log"}.get(name)
    if pattern:
        for log in work.glob(pattern):
            target = out / (name + "-logs") / log.parent.name / log.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(log, target)
    if name == "regression":
        notebook = work / "test_example_notebook/example.json"
        if notebook.is_file():
            shutil.copyfile(notebook, out / "notebook.json")


def plan(source, runtime, work, out, version, jobs):
    launcher = runtime / "sage.exe"
    windows = source / "windows"
    host = [sys.executable, "-I", "-B", "-X", "utf8", "-u"]

    def cli(text):
        check(text.strip() == version, f"Expected {version}, got {text.strip()!r}")
        return {"version": version}

    def metadata(text):
        return validate_identity(source, runtime, version, json.loads(text))

    yield "version", [launcher, "--version"], 120, cli
    yield "metadata", [launcher, "--python", "-B", "-P", "-c", PROBE, runtime, version], 120, metadata

    # test_ctrl_c creates a private console and temporary files next to its
    # script. Give the regression runner a disposable copy of its tests.
    runner = work / "runner"
    shutil.copytree(windows / "tests", runner / "tests", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(windows / "regression.py", runner / "regression.py")
    for name, script, timeout, options in [
        ("regression", runner / "regression.py", 3600, ["--jobs", jobs]),
        ("accept", windows / "verify.py", 1800, ["--jobs", jobs, "--timeout", "180", "--expect-version", version]),
        ("imports", windows / "check_imports.py", 1800, ["--jobs", jobs, "--timeout", "180"]),
        ("pe-audit", windows / "pe_audit.py", 900, []),
    ]:
        path = work / name / (name + ".json")

        def verify(text, name=name, path=path):
            report = json.loads(path.read_text(encoding="utf-8"))
            if name == "regression":
                nb = json.loads((path.parent / "test_example_notebook/example.json").read_text(encoding="utf-8"))
                check(len(nb) == 4 and min(nb[-1]["png_dimensions"]) > 150, "Incomplete notebook results")
            return validate_suite(name, report, version, runtime)

        yield name, [*host, script, runtime, "--output", path, *options], timeout, verify

    for module, options in [("functional", ["--optional=sage"]),
                            ("cython", ["--long", "--optional=sage,sage.misc.cython"])]:
        path = source / f"src/sage/misc/{module}.py"
        yield "doctest-" + module, [launcher, "-t", *options, path], 600, doctest_count

    site, = [s for s in runtime.glob("lib/python*/site-packages/sage") if (s / "version.py").is_file()]
    xml = work / "doctest-pytest.xml"
    yield "doctest-pytest", [
        launcher, "--python", "-B", "-P", "-m", "pytest", "-p", "no:cacheprovider",
        "-c", source / "pyproject.toml", "--rootdir", site, "--confcutdir", site,
        "--doctest", "-vv", "--tb=short", "--junitxml", xml, *(site / f for f in DOCS)
    ], 1200, lambda text: pytest_counts(xml)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "runtime", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--jobs", choices=("1", "2"), default="2")
    args = parser.parse_args(argv)
    source, runtime, out = (x.resolve() for x in (args.source, args.runtime, args.out))
    if out.is_relative_to(runtime) or out.is_relative_to(source):
        parser.error("Choose a report directory outside the runtime and source trees")
    out.mkdir(parents=True, exist_ok=True)
    summary = out / "summary.json"
    started = time.monotonic()
    stages = []
    report = dict(status="running", version=None, stages=stages, passed=0, failed=0,
                  total=len(STAGES), pending=len(STAGES))
    save(summary, report)
    try:
        check(sys.platform == "win32", "A native Windows host is required")
        version = (source / "VERSION.txt").read_text(encoding="utf-8-sig").strip()
        check(version and not any(c.isspace() for c in version), "Invalid Sage VERSION.txt")
        report["version"] = version
        check((runtime / "sage.exe").is_file(), "Missing runtime/sage.exe")
        with tempfile.TemporaryDirectory(prefix="sage-ci-", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            for name, cmd, timeout, validate in plan(source, runtime, work, out, version, args.jobs):
                check(name == STAGES[len(stages)], f"Unexpected stage: {name}")
                print(f"Running {name} (timeout {timeout}s)", flush=True)
                row = run_stage(name, cmd, timeout, work, out, validate)
                stages.append(row)
                report["pending"] -= 1
                report["passed" if row["status"] == "passed" else "failed"] += 1
                save(summary, report)
                print(f"{name}: {row['status']} in {row['seconds']}s, see {row['log']}", flush=True)
                if "error" in row:
                    print(row["error"], flush=True)
                if name in {"regression", "accept", "imports", "pe-audit"}:
                    collect(name, work / name, out)
                elif name == "doctest-pytest" and (work / "doctest-pytest.xml").is_file():
                    shutil.copyfile(work / "doctest-pytest.xml", out / "doctest-pytest.xml")
                if name in {"version", "metadata"} and row["status"] != "passed":
                    break
    except Exception as exc:
        report["error"] = str(exc)
        traceback.print_exc()
    passed = "error" not in report and report["passed"] == report["total"] and report["pending"] == 0
    report.update(status="passed" if passed else "failed", seconds=round(time.monotonic() - started, 2))
    save(summary, report)
    print(f"Runtime {report['status']}: {report['passed']}/{report['total']} stages, see {summary}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
