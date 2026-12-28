"""Rebuild the Windows launchers, patched Sage extensions, libraries and solvers.

Run this with a host Python 3.12+ with zstandard and pefile, a UCRT64 toolchain
and the unpacked Sage runtime. Components may download their pinned inputs.
Build products go under --work. Use install.py separately to deploy them.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from sage_version import HERE, STAGE_RECORD, source_info, write_json


# Keep these locations in sync with install.py. Run dependencies first.
STEPS = {
    "launcher": "launcher",
    "ginac": "ginac",
    "extensions": "extensions",
    "polynomials": "poly",
    "singular": "launcher",
    "singular_core": "singular-core",
    "singular_resources": "launcher",
    "singular_cli": "launcher",
    "matrices": "matrices",
    "minpoly": "minpoly",
    "padics": "padics",
    "pbori": "pbori",
    "eclib": "eclib",
    "libec": "eclfix",
    "pari_errors": "pari_errors",
    "spawn": "spawn",
    "meataxe": "meataxe",
    "graphs": "graphs",
    "generators": "graphs/nauty",
    "optional": "optional",
    "scip": "scip",
    "cvxpy": "cvxpy",
}

LAUNCHER_FILES = ("build.ps1", "sage.c", "gap.c", "quote.h", "gap_manifest.py",
                  "python-utf8.c", "utf8.manifest", "utf8.rc")
WITH_POLY = {"singular", "singular_cli", "singular_core"}
WITH_GINAC = {"extensions", "polynomials", "singular_resources"} | WITH_POLY
WITH_JOBS = {"ginac", "polynomials", "optional", "eclib", "libec", "cvxpy", "singular_core"}
EXTRA_FILES = {
    "singular": ("dlfcn.h",),
    "singular_cli": ("singular_win32.cpp", "utf8.manifest"),
    "minpoly": ("linbox_flint_windows.pyx",),
    "spawn": ("gp_launcher.c", "gap_manifest.py"),
    "generators": ("build_graphs.py", "shortg_windows.c"),
    "cvxpy": ("cvxpy_sources.json",),
}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1],
                        help="patched Sage source root (defaults to this checkout)")
    parser.add_argument("--runtime", type=Path, help="SageMath UCRT64 Python 3.14 runtime")
    parser.add_argument("--work", type=Path, default=Path("work"),
                        help="build directory (default: ./work)")
    parser.add_argument("--toolchain", type=Path, help="UCRT64 prefix (default: WORK/ucrt/ucrt64)")
    parser.add_argument("--jobs", type=int, default=3,
                        help="parallel jobs for components supporting --jobs")
    parser.add_argument("--only", choices=STEPS, nargs="+",
                        help="build selected components and their prerequisites")
    parser.add_argument("--fresh", action="store_true",
                        help="recompile cached GiNaC objects after header or compiler changes")
    parser.add_argument("--offline", action="store_true",
                        help="require cached archives and a local Singular checkout")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the build sequence without writing files or downloading inputs")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    args.source = args.source.resolve()
    args.identity = source_info(args.source)
    version = args.identity["sage_version"]
    args.runtime = (args.runtime or args.source.parent / f"SageMath-{version}-win64").resolve()
    args.work = args.work.resolve()
    args.toolchain = (args.toolchain or args.work / "ucrt/ucrt64").resolve()
    return args


def main():
    args = parse_args()
    source, runtime, work, tc = args.source, args.runtime, args.work, args.toolchain
    scripts = HERE
    selected = set(args.only or STEPS)
    if "singular_cli" in selected:
        selected.add("singular_resources")
    if selected & WITH_POLY:
        selected.add("polynomials")
    if selected & WITH_GINAC:
        selected.add("ginac")

    shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe") or "powershell.exe"
    kernel_info = source / "src/sage/ext_data/gap/kernel-info.g"
    if not args.dry_run:
        if os.name != "nt":
            raise SystemExit("Use a native Windows Python installation.")
        required = [tc / "bin/gcc.exe"]
        if "launcher" in selected:
            required += [scripts / name for name in LAUNCHER_FILES]
            required += [kernel_info, runtime / "bin/gap-real.exe"]
        if selected & {"spawn", "launcher"}:
            if not importlib.util.find_spec("pefile"):
                raise SystemExit("Install pefile in the host Python environment.")
        if selected & {"launcher", "singular_cli"}:
            required.append(tc / "bin/windres.exe")
        if selected - {"scip", "singular_resources", "singular_cli", "libec"}:
            required.append(runtime / "bin/libpython3.14.dll")
        if selected - {"launcher", "libec", "singular_resources", "singular_cli"}:
            required.append(tc / "include/python3.14/Python.h")
        if selected - {"launcher", "scip", "cvxpy", "ginac", "libec", "singular_resources", "singular_cli"}:
            required += [tc / "bin/python.exe", runtime / "lib/python3.14/site-packages/Cython/__init__.py"]
        if selected - {"launcher", "scip", "minpoly", "spawn", "pari_errors", "padics", "meataxe", "generators"}:
            required.append(tc / "bin/g++.exe")
        if selected & {"optional", "graphs", "generators", "scip"} and not importlib.util.find_spec("zstandard"):
            raise SystemExit("Install zstandard in the host Python environment.")
        if "scip" in selected:
            required.append(tc / "lib/libpython3.14.dll.a")
        if "cvxpy" in selected:
            required.append(tc / "bin/libpython3.dll")
        if "ginac" in selected:
            required.append(tc / "bin/ar.exe")
        if selected - {"launcher", "scip", "cvxpy", "ginac", "extensions"}:
            required.append(tc / "bin/objdump.exe")
        required += [scripts / f"build_{name}.py" for name in selected - {"launcher"}]
        required += [scripts / f for name in selected for f in EXTRA_FILES.get(name, ())]
        missing = {str(path) for path in required if not path.is_file()}
        if missing:
            raise SystemExit("Missing native build inputs:\n" + "\n".join(sorted(missing)))

    record = work / STAGE_RECORD
    completed = set()
    if not args.dry_run:
        if record.is_file():
            previous = json.loads(record.read_text(encoding="utf-8"))
            if previous.get("source") != args.identity:
                raise SystemExit("The work directory belongs to a different Sage version. Use a fresh build directory.")
            completed.update(previous.get("components", []))
        # A failed or interrupted rebuild must not leave an apparently complete stamp.
        completed.difference_update(selected)
        write_json(record, {"source": args.identity, "components": sorted(completed)})
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    if args.offline:
        env["SAGE_WINDOWS_OFFLINE"] = "1"
        env["GIT_NO_LAZY_FETCH"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    # git apply in a component's scratch folder must not discover the parent
    # Sage repository when --work is a subdirectory of the checkout.
    env["GIT_CEILING_DIRECTORIES"] = str(work)
    start = time.monotonic()
    for i, name in enumerate((key for key in STEPS if key in selected), 1):
        dest = work / STEPS[name]
        print(f"[{i}/{len(selected)}] {name} -> {dest}", flush=True)
        step_env = env.copy()
        if name == "launcher":
            # build.ps1 writes its outputs beside itself. Run a staged copy so
            # the source checkout remains untouched.
            if not args.dry_run:
                dest.mkdir(parents=True, exist_ok=True)
                for filename in LAUNCHER_FILES:
                    shutil.copy2(scripts / filename, dest / filename)
                shutil.copy2(kernel_info, dest / kernel_info.name)
            cmd = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", dest / "build.ps1", "-Compiler", tc / "bin/gcc.exe",
                   "-Runtime", runtime, "-Python", sys.executable]
        else:
            cmd = [sys.executable, "-B", scripts / f"build_{name}.py", "--dest", dest]
            if name != "scip":
                cmd += ["--runtime", runtime]
            if name == "ginac":
                cmd += ["--sage", source, "--ucrt", tc, "--singular", dest / "Singular",
                        "--check-link"]
                if args.fresh:
                    cmd.append("--fresh")
            elif name == "scip":
                cmd += ["--ucrt", tc]
            elif name == "cvxpy":
                cmd += ["--toolchain", tc]
            else:
                cmd += ["--source", source, "--toolchain", tc]
            if name in WITH_GINAC:
                cmd += ["--ginac", work / STEPS["ginac"]]
            if name in WITH_POLY:
                cmd += ["--poly", work / STEPS["polynomials"]]
            if name == "libec":
                cmd += ["--archive", work / STEPS["eclib"] / "eclib-20250627.tar.bz2"]
            if name == "pari_errors" and args.offline:
                cmd.append("--offline")
            if name in WITH_JOBS:
                cmd += ["--jobs", str(args.jobs)]
        if args.dry_run:
            print(subprocess.list2cmdline(cmd))
            continue
        try:
            subprocess.run(cmd, env=step_env, check=True)
        except (OSError, subprocess.CalledProcessError) as error:
            raise SystemExit(f"Native build stopped at {name}: {error}") from error
        completed.add(name)
        write_json(record, {"source": args.identity, "components": sorted(completed)})
    if not args.dry_run:
        print(f"Built {len(selected)} components in {time.monotonic() - start:.1f} s under {work}.")


if __name__ == "__main__":
    main()
