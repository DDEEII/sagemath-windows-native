"""Build SageMath MeatAxe extensions with GCC UCRT64 for CPython 3.14.

Run from the workspace root. The resulting stage/ is a runtime overlay
with a DLL, its license, multiplication tables, and both native modules.
The existing Sage installation and compiler are used read-only.
"""
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import shutil
import subprocess

# https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-shared_meataxe
PACKAGE = "mingw-w64-ucrt-x86_64-shared_meataxe-1.0.3-1-any.pkg.tar.zst"
SHA256 = "f1db051a89950c207595cb479dc6b39e5a544e7016615bf7735d36fe7086d5fe"
REPO = "https://repo.msys2.org/mingw/ucrt64/"


def build(source, runtime, toolchain, dest):
    src = source / "src"
    packages = Path("lib/python3.14/site-packages")
    site = runtime / packages
    bindir = runtime / "bin"
    tcbin = toolchain / "bin"
    stage = dest / "stage"
    dest.mkdir(exist_ok=True, parents=True)
    pkg = dest / PACKAGE
    if not pkg.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {pkg}")
        subprocess.run(["curl.exe", "-fsSL", "--retry", "3", REPO + PACKAGE, "-o", pkg], check=True)
    if hashlib.sha256(pkg.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Unexpected SharedMeatAxe package checksum")
    subprocess.run(["tar.exe", "-xf", pkg, "-C", dest, "ucrt64/include/meataxe.h",
                    "ucrt64/bin/libmtx-0.dll", "ucrt64/lib/libmtx.dll.a",
                    "ucrt64/share/meataxe", "ucrt64/share/licenses/shared_meataxe"], check=True)
    prefix = dest / "ucrt64"
    (stage / "bin").mkdir(parents=True, exist_ok=True)
    dll = stage / "bin/libmtx-0.dll"
    shutil.copy2(prefix / "bin/libmtx-0.dll", dll)
    shutil.copytree(prefix / "share", stage / "share", dirs_exist_ok=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ['PATH']]))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)

    def run(*cmd):
        subprocess.run(cmd, cwd=src, env=env, check=True)

    def audit(binary):
        imports = subprocess.check_output([tcbin / "objdump.exe", "-p", binary], env=env).lower()
        if b"msys-2.0.dll" in imports or b"cygwin1.dll" in imports:
            raise RuntimeError("Unexpected dependency on POSIX emulation")
        if binary.suffix == ".pyd" and b"libmtx-0.dll" not in imports:
            raise RuntimeError("Missing shared MeatAxe runtime dependency")
        print(hashlib.sha256(binary.read_bytes()).hexdigest(), binary.name, flush=True)

    audit(dll)
    includes = [prefix / "include", toolchain / "include/python3.14", site / "cysignals",
                site / "numpy/_core/include", src]
    includes += [src / "sage" / name for name in
                 ("cpython", "ext", "libs/flint", "libs/ntl", "rings", "rings/finite_rings")]
    directives = ("auto_pickle=False,autotestdict=False,binding=True,"
                  "c_api_binop_methods=True,cdivision=True,cpow=True,"
                  "embedsignature=True,fast_getattr=True")
    for package, name in [("libs", "meataxe"), ("matrix", "matrix_gfpn_dense")]:
        code = dest / (name + ".c")
        pyd = stage / packages / "sage" / package / (name + ".cp314-mingw_x86_64_ucrt_gnu.pyd")
        pyd.parent.mkdir(parents=True, exist_ok=True)
        run(tcbin / "python.exe", "-I", "-B", "-c",
            "import sys; sys.path.insert(0, sys.argv.pop(1)); "
            "from Cython.Compiler.Main import setuptools_main; "
            "sys.argv.pop(0); setuptools_main()",
            site, "-3", "--module-name", f"sage.{package}.{name}", "-I", ".",
            "--embed-positions", "-X", directives, "-o", code, f"sage/{package}/{name}.pyx")
        run(tcbin / "gcc.exe", "-std=c17", "-O2", "-g0", "-DNDEBUG", "-fno-strict-aliasing",
            "-shared", "-Wl,--no-insert-timestamp", "-s", *["-I" + str(p) for p in includes],
            code, prefix / "lib/libmtx.dll.a", bindir / "libpython3.14.dll",
            bindir / "libgmp-10.dll", "-o", pyd)
        audit(pyd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--runtime", type=Path, default=None)
    parser.add_argument("--toolchain", type=Path, default=Path("work/ucrt/ucrt64"))
    parser.add_argument("--dest", type=Path, default=Path("work/meataxe"))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
