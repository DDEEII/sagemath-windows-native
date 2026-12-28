"""Compile Sage's bundled GiNaC as a native Windows x64 archive.

Example from the workspace root:
    python outputs/sage/windows/build_ginac.py --fresh --check-link

The compiler prefix must contain GCC, Python 3.14 headers, FLINT and GMP.
Only public Factory headers are needed from the specified Singular release.
Their installed form is generated below from that project's templates.
"""
import argparse
import concurrent.futures
import os
from pathlib import Path
from sage_version import component_args
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BASE = Path.cwd()
SINGULAR_URL = "https://github.com/Singular/Singular.git"
SINGULAR_COMMIT = "fc93f43aefd9c6fa6a606ce46eb9f34864d8baee"  # Release-4-4-1


def factory_headers(singular, inc):
    """Extract the public sections as in Factory's bin/makeheader script."""
    if not singular.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {singular}")
        subprocess.run(["git", "clone", "--depth", "1", "-c", "core.autocrlf=false",
                        "--branch", "Release-4-4-1", "--single-branch",
                        SINGULAR_URL, singular], check=True)
    commit = subprocess.check_output(["git", "-C", singular, "rev-parse", "HEAD"],
                                     text=True).strip()
    if commit != SINGULAR_COMMIT:
        raise ValueError(f"Expected Singular {SINGULAR_COMMIT}, found {commit}")

    folder = singular / "factory"
    dest = inc / "factory"
    shutil.copytree(folder / "include/factory", dest, dirs_exist_ok=True)
    for name in ("globaldefs.h", "si_log2.h"):
        shutil.copy2(folder / name, dest / name)

    # LLP64, GCC's standard C++ headers and GMP, no internal assertions.
    options = ["HAVE_CSTDIO", "HAVE_IOSTREAM", "NOASSERT", "HAVE_GMP"]
    cfg = "".join("#define " + item + " 1\n" for item in options)
    cfg += "#define SIZEOF_LONG 4\n#define SIZEOF_VOID_P 8\n#define SIZEOF_INT 4\n"

    def paste(match):
        if match[2] == "config.h":
            return cfg
        contents = (folder / match[2]).read_text(encoding="latin-1")
        if match[1]:
            sections = re.findall(r"^/\*BEGINPUBLIC\*/\n(.*?)^/\*ENDPUBLIC\*/$",
                                  contents, re.S | re.M)
            return "\n".join(sections)
        return contents

    for name in ("factoryconf", "factory"):
        template = (folder / (name + ".template")).read_text(encoding="latin-1")
        header = re.sub(r'/\*MAKEHEADER( PUBLIC ONLY)?\*/\n#include "([^"]+)"',
                        paste, template)
        (dest / (name + ".h")).write_text(header, encoding="latin-1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ucrt", type=Path, default=BASE / "work/ucrt/ucrt64")
    parser.add_argument("--sage", type=Path, default=HERE.parent)
    parser.add_argument("--singular", type=Path, default=BASE / "work/ginac/Singular")
    parser.add_argument("--dest", type=Path, default=BASE / "work/ginac")
    parser.add_argument("--runtime", type=Path, default=None)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--check-link", action="store_true")
    parser.add_argument("--fresh", action="store_true",
                        help="Force recompilation, e.g. if headers or compiler changed")
    args = component_args(parser)
    src = args.sage.resolve() / "src/sage/symbolic/ginac"
    pre = args.ucrt.resolve()
    out = args.dest.resolve()
    inc = out / "include"
    obj = out / "obj"
    obj.mkdir(exist_ok=True, parents=True)
    inc.mkdir(exist_ok=True, parents=True)
    factory_headers(args.singular.resolve(), inc)
    env = os.environ.copy()
    env["PATH"] = str(pre / "bin") + os.pathsep + env["PATH"]
    compiler = pre / "bin/g++.exe"
    flags = ["-std=c++17", "-O1", "-g0", "-DNDEBUG", "-fno-strict-aliasing",
             "-Wa,-mbig-obj", "-I" + str(pre / "include/python3.14"),
             "-I" + str(inc), "-I" + str(src), "-I" + str(src.parents[1] / "libs/gmp")]
    # GCC may spell __FILE__ with either separator, including in static objects
    # linked into the final symbolic extension.
    for root, target in ((args.sage.resolve(), "sage-source"), (out, "build/ginac"),
                         (pre, "build/ucrt/ucrt64")):
        for spelling in dict.fromkeys((str(root), root.as_posix())):
            flags.append(f"-ffile-prefix-map={spelling}={target}")
    # Rebuild old cached objects once, even when their source dates did not change.
    mapped = obj / ".prefix-mapped"
    reuse = not args.fresh and mapped.is_file()
    mapped.unlink(missing_ok=True)

    def compile_unit(cpp):
        target = obj / f"{cpp.stem}.o"
        if reuse and target.exists() and target.stat().st_mtime > cpp.stat().st_mtime:
            return True
        tmp = target.with_suffix(".tmp.o")
        cmd = [compiler, "-c", *flags, cpp, "-o", tmp]
        log_path = obj / f"{cpp.stem}.log"
        with log_path.open("w") as log:
            ok = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env).returncode == 0
        if ok:
            tmp.replace(target)
            print("OK", cpp.name, flush=True)
        else:
            print("FAILED", cpp.name, "see", log_path, flush=True)
        return ok

    sources = sorted(src.glob("*.cpp"), key=lambda p: (p.name in ("numeric.cpp", "mpoly-singular.cpp"), p.name))
    expected = set(re.findall(r"'ginac/([^']+\.cpp)'", (src.parent / "meson.build").read_text()))
    if not expected or {p.name for p in sources} != expected:
        raise ValueError("GiNaC source list differs from Sage's Meson build definition")
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        oks = list(pool.map(compile_unit, sources))
    print("Success:", sum(oks), "Total:", len(oks))
    if not all(oks):
        sys.exit(1)
    archive = out / "libpynac.a"
    tmp = out / "libpynac.tmp.a"
    tmp.unlink(missing_ok=True)
    subprocess.run([pre / "bin/ar.exe", "rcs", tmp, *[obj / (p.stem + ".o") for p in sources]],
                   check=True, env=env)
    tmp.replace(archive)
    mapped.touch()
    if args.check_link:
        runtime = args.runtime.resolve() / "bin"
        dlls = ["libfactory-4-4-1.dll", "libflint-24.dll", "libgsl-28.dll",
                "libgmp-10.dll", "libpython3.14.dll"]
        subprocess.run([compiler, "-shared", "-o", out / "libtest.dll",
                        "-Wl,--whole-archive", archive, "-Wl,--no-whole-archive",
                        *[runtime / dll for dll in dlls]], check=True, env=env)


if __name__ == "__main__":
    main()
