"""Compare delivered Sage extensions with the pinned archive and local build.

Run with the same host Python and 7-Zip as prepare_runtime.py. No downloads,
installation, or imports from the installed Sage runtime are needed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


SITE = Path("lib/python3.14/site-packages")
SAGE = SITE / "sage"
BINARY = {".exe", ".dll", ".pyd"}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def base_hashes(base, archive, sevenzip, scratch):
    # Verify the original archive even when the working runtime is an upgraded
    # copy. A previous installation is not an independent reference.
    if archive.stat().st_size != base.SIZE or sha(archive) != base.SHA256:
        raise ValueError(f"Incorrect upstream archive: {archive}")
    exe = base.find_archiver(sevenzip)
    with tempfile.TemporaryDirectory(prefix="sage-inventory-", dir=scratch) as out:
        pattern = (Path(base.ROOT) / SAGE / "*.pyd").as_posix()
        subprocess.run([exe, "x", "-bd", "-y", "-r", archive, pattern, "-o" + out],
                       check=True, stdout=subprocess.DEVNULL)
        root = Path(out) / base.ROOT / SAGE
        files = {f.relative_to(root).as_posix(): sha(f) for f in root.rglob("*.pyd")}
        if not files:
            raise RuntimeError("The reference archive yielded no Sage extensions.")
        return files


def installer_inputs(install, work):
    """Map shipped paths to build outputs, including both names of sage.exe."""
    plan = {}

    def add(dest, src):
        if dest in plan and plan[dest] != src:
            raise ValueError(f"Conflicting installer inputs for {dest}")
        plan[dest] = src

    for folder in install.BUNDLES:
        prefix = work / folder
        if not prefix.is_dir():
            raise FileNotFoundError(prefix)
        for binary in prefix.rglob("*"):
            if binary.is_file() and binary.suffix.lower() in BINARY:
                add(binary.relative_to(prefix), binary)
    for name, folder in install.MODULE_PATHS.items():
        binary = work / (name + install.SUFFIX)
        add(SAGE / folder / binary.name, binary)
    for name in install.PARI_MODULES:
        add(SITE / "cypari2" / Path(name).name, work / name)
    for name in install.TOOLS:
        add(Path("bin") / Path(name).name, work / name)
    add(Path("sage.exe"), work / "launcher/sage.exe")
    return plan


def category(path):
    """Follow the build recipes, which also stage selected prebuilt binaries."""
    name = path.as_posix()
    if name in {"sage.exe", "bin/gp-2.17.exe"}:
        return "launcher_aliases"
    if name in {"bin/gap-real.exe", "libexec/pari-gp/gp.exe"}:
        return "manifest_only"
    if name in {"bin/sage.exe", "bin/python-utf8.exe", "bin/gap.exe", "bin/gp.exe"}:
        return "compiled_launchers"
    if name.startswith("bin/nauty-") or name in {
        "bin/Singular.exe", "bin/libSingular-4-4-1.dll", "bin/libec-14.dll",
        "bin/libsingular_resources-4-4-1.dll", "bin/buckygen.exe",
        "bin/fullgen.exe", "bin/plantri.exe",
    }:
        return "compiled_third_party"
    if path.is_relative_to(SITE):
        module = path.relative_to(SITE).as_posix().split(".", 1)[0]
        if module in {
            "cypari2/handle_error", "cypari2/closure", "pyscipopt/scip", "_cvxcore",
            "_cvxpy_sparsecholesky", "_ecos", "cvxopt/glpk", "highspy/_core",
            "osqp/ext_builtin", "scs/_scs_direct", "scs/_scs_indirect",
        } and path.suffix == ".pyd":
            return "compiled_third_party"
        if (module in {"clarabel/clarabel", "clarabel/python3", "cvxopt/amd",
                       "cvxopt/cholmod", "cvxopt/dsdp", "cvxopt/fftw", "cvxopt/gsl",
                       "cvxopt/umfpack"} or path.parent == SITE / "pyscipopt.libs"):
            return "prebuilt_third_party"
    if name in {"bin/libbliss.dll", "bin/libmtx-0.dll", "bin/benzene.exe",
                "libexec/pari-gp/libpari.dll",
                "bin/libcamd.dll", "bin/libccolamd.dll", "bin/libcholmod.dll",
                "bin/libfftw3-3.dll", "bin/libumfpack.dll"}:
        return "prebuilt_third_party"
    raise ValueError(f"Review the build recipe for new binary {name}")


def inventory(runtime, work, install, base, original, report=None):
    plan = installer_inputs(install, work)
    if report:
        from refresh_metadata import validate_report
        from sage_version import RUNTIME_RECORD
        rebuilt, digest = validate_report(runtime, report)
        marker = json.loads((runtime / RUNTIME_RECORD).read_bytes())
        if marker.get("scope") != "all-sage-extensions" or marker.get("report_sha256") != digest:
            raise ValueError("The installed build record does not match the full compiler report.")
        plan = {key: value for key, value in plan.items() if not key.is_relative_to(SAGE)}
        plan.update({key: work / "fullcc/stage" / key for key in rebuilt})
    sage = {"rebuilt_replacements": {}, "rebuilt_additions": {},
            "reused_from_archive": {}, "unverified": {}}
    others = {}
    problems = {}
    current = {p.relative_to(runtime) for p in (runtime / SAGE).rglob("*.pyd")}
    if not current:
        raise RuntimeError("No Sage extensions found in the target runtime.")
    for path in sorted(current | set(plan), key=lambda p: p.as_posix()):
        src = plan.get(path)
        actual = sha(runtime / path) if (runtime / path).is_file() else None
        built = sha(src) if src and src.is_file() else None
        name = path.as_posix()
        if src and (not built or actual != built):
            problems[name] = {"work_path": src.relative_to(work).as_posix(),
                              "work_sha256": built, "runtime_sha256": actual}
        if not actual:
            continue
        if path in current:
            rel = path.relative_to(SAGE).as_posix()
            prior = original.get(rel)
            if prior == actual and not report:
                key = "reused_from_archive"
            elif actual == built:
                key = "rebuilt_replacements" if prior else "rebuilt_additions"
            else:
                key = "unverified"
                problems.setdefault(name, {"runtime_sha256": actual, "archive_sha256": prior})
            sage[key][rel] = actual
        elif actual == built:
            others.setdefault(category(path), {})[name] = actual
    removed = sorted(set(original) - {p.relative_to(SAGE).as_posix() for p in current})
    counts = {key: len(rows) for key, rows in sage.items()}
    return {
        "scope": "Sage 扩展覆盖运行目录 sage 包内全部 .pyd。其他文件仅统计 install.py 从编译目录部署的 .exe、.dll 和 .pyd，不涵盖基础运行时和独立安装的 Jupyter。",
        "method": ("全量构建按编译报告、编译目录和安装目录三方校验 Sage 扩展的 SHA-256。"
                   if report else "增量构建按安装清单和编译目录校验，扩展与原始包逐字节相同则记为复用。")
                  + "第三方文件按构建脚本区分源码编译与预编译分发包。别名及只改清单的 GAP 和 GP 内核单列。",
        "full_build_report_sha256": digest if report else None,
        "reference_archive": {"name": base.ASSET, "sha256": base.SHA256},
        "sage_pyd_counts": {"installed": len(current), "archive": len(original),
                            "rebuilt": counts["rebuilt_replacements"] + counts["rebuilt_additions"],
                            **counts, "removed": len(removed)},
        "other_file_counts": {key: len(rows) for key, rows in sorted(others.items())},
        "installer_files_checked": len(plan),
        "issues": problems,
        "sage_pyd_root": SAGE.as_posix(),
        "sage_pyd_sha256": sage,
        "removed_sage_pyd": removed,
        "other_runtime_relative_sha256": dict(sorted(others.items())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, default=Path(__file__).resolve().parent,
                        help="directory containing install.py and prepare_runtime.py")
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--source", type=Path, help="Patched Sage checkout, for the default runtime name")
    parser.add_argument("--work", type=Path, default=Path("work"))
    parser.add_argument("--archive", type=Path, help="original .7z (default: WORK/native.7z)")
    parser.add_argument("--report", type=Path, help="full-build.json after compiling all extensions")
    parser.add_argument("--sevenzip", type=Path)
    parser.add_argument("--scratch", type=Path, help="parent for temporary extraction")
    parser.add_argument("--output", type=Path, help="UTF-8 JSON (default: stdout)")
    args = parser.parse_args()
    windows = args.windows.resolve(strict=True)
    work = args.work.resolve(strict=True)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(windows))
    import install
    from sage_version import default_runtime
    runtime = (args.runtime or default_runtime(args.source or windows.parent)).resolve(strict=True)
    import prepare_runtime
    original = base_hashes(prepare_runtime, args.archive or work / "native.7z",
                           args.sevenzip, args.scratch or work)
    report = inventory(runtime, work, install, prepare_runtime, original, args.report)
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf-8", newline="\n")
        print(json.dumps(report["sage_pyd_counts"]))
    else:
        sys.stdout.buffer.write(data.encode("utf-8"))
    if report["issues"]:
        raise SystemExit(f"{len(report['issues'])} mismatches. Check issues in the report.")


if __name__ == "__main__":
    main()
