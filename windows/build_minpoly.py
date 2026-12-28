"""Build the native Win64 dense FLINT bridge against the existing Sage Cython ABI."""
from pathlib import Path
from sage_version import SOURCE, component_args
import argparse
import hashlib
import os
import shutil
import subprocess


def build(source, runtime, toolchain, dest):
    src = source / "src"
    site = runtime / "lib/python3.14/site-packages"
    tc = toolchain / "bin"
    dest.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tc), os.environ["PATH"]]))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    name = "linbox_flint_interface"
    pyx = dest / (name + ".pyx")
    declaration = src / "sage/libs/linbox" / (name + ".pxd")
    shutil.copyfile(Path(__file__).with_name("linbox_flint_windows.pyx"), pyx)
    shutil.copyfile(declaration, pyx.with_suffix(".pxd"))
    code = pyx.with_suffix(".c")
    pyd = dest / (name + ".cp314-mingw_x86_64_ucrt_gnu.pyd")
    subprocess.run([
        tc / "python.exe", "-I", "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv.pop(1)); "
        "from Cython.Compiler.Main import setuptools_main; "
        "sys.path.pop(0); setuptools_main()",
        site, "-3", "--module-name", "sage.libs.linbox." + name,
        "-I", src, "--embed-positions", "-o", code, pyx
    ], cwd=dest, env=env, check=True)
    subprocess.run([
        tc / "gcc.exe", "-std=c17", "-O2", "-g0", "-DNDEBUG", "-fno-strict-aliasing",
        "-shared", "-Wl,--no-insert-timestamp", "-s",
        "-I" + str(toolchain / "include/python3.14"),
        "-I" + str(src / "sage/libs/flint"), "-I" + str(src),
        code, runtime / "bin/libpython3.14.dll", runtime / "bin/libflint-24.dll", "-o", pyd,
    ], cwd=dest, env=env, check=True)
    imports = subprocess.check_output([tc / "objdump.exe", "-p", pyd], env=env).lower()
    if any(n in imports for n in (b"msys-2.0.dll", b"cygwin1.dll", b"liblinbox", b"libgivaro")):
        raise RuntimeError("Unexpected DLL in FLINT adapter")
    for operation in (b"minpoly", b"charpoly", b"mul", b"rank", b"det"):
        if b"fmpz_mat_" + operation not in imports:
            raise RuntimeError("Missing FLINT operation " + operation.decode())
    print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--runtime", type=Path, default=None)
    parser.add_argument("--toolchain", type=Path, default=Path("work/ucrt/ucrt64"))
    parser.add_argument("--dest", type=Path, default=Path("work/minpoly"))
    build(**{k: v.resolve() for k, v in vars(component_args(parser)).items()})
