"""Build the native Sage libSingular extension using the staged UCRT64 headers.

Run from the workspace root. All generated headers, Cython and build products
stay under --dest. The Sage source tree and runtime are read-only.
"""

import hashlib
import os
import shutil
import subprocess as sp
import tarfile
import urllib.request as url
from argparse import ArgumentParser
from pathlib import Path
from sage_version import SOURCE, component_args

args = ArgumentParser()
for k, v in dict(
    source=SOURCE,
    runtime=None,
    toolchain="work/ucrt/ucrt64",
    dest="work/launcher",
    poly="work/poly",
    ginac="work/ginac",
).items():
    args.add_argument("--" + k, type=Path, default=Path(v) if v is not None else None)
a = component_args(args)
dest = a.dest.resolve()
dest.mkdir(exist_ok=True, parents=True)
src = a.source.resolve() / "src"
runtime = a.runtime.resolve()
site = runtime / "lib/python3.14/site-packages"
bin = runtime / "bin"
tc = a.toolchain.resolve()
inc = dest / "include"
gv = inc / "givaro"
gv.mkdir(parents=True, exist_ok=True)
archive = dest / "givaro-4.2.1.tar.gz"
if not archive.exists():
    if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
        raise RuntimeError(f"Offline cache missing or invalid: {archive}")
    archive.write_bytes(
        url.urlopen(
            "https://github.com/linbox-team/givaro/releases/download/v4.2.1/givaro-4.2.1.tar.gz",
            timeout=40,
        ).read()
    )
if (
    hashlib.sha256(archive.read_bytes()).hexdigest()
    != "feefb7445842ceb756f8bb13900d975b530551e488a2ae174bda7b636251de43"
):
    raise ValueError("Unexpected Givaro 4.2.1 archive digest")
with tarfile.open(archive) as files:
    for f in files:
        if not f.isfile() or not f.name.endswith((".h", ".inl", ".hpp")):
            continue
        if f.name.endswith("/givaro-config.h"):
            (inc / "givaro-config.h").write_bytes(files.extractfile(f).read())
        if "/src/" in f.name:
            target = next(
                (inc / sub for sub in ("gmp++", "recint") if f"/{sub}/" in f.name), gv
            )
            target.mkdir(exist_ok=True)
            (target / Path(f.name).name).write_bytes(files.extractfile(f).read())
random = gv / "givrandom.h"
random.write_bytes(random.read_bytes().replace(b"# include <sys/resource.h>", b""))
shutil.copyfile(Path(__file__).parent / "dlfcn.h", inc / "dlfcn.h")
sing = a.poly.resolve() / "include"
includes = [
    inc,
    sing,
    sing / "singular",
    a.ginac.resolve() / "include",
    tc / "include/python3.14",
    site / "cysignals",
    site / "numpy/_core/include",
    src,
]
includes.extend(
    src / "sage" / name
    for name in (
        "cpython",
        "ext",
        "libs/flint",
        "libs/ntl",
        "libs/gmp",
        "libs/singular",
        "rings",
        "rings/finite_rings",
        "rings/polynomial",
    )
)
libs = [
    bin / dll
    for dll in (
        "libpython3.14.dll",
        "libgmp-10.dll",
        "libflint-24.dll",
        "libfactory-4-4-1.dll",
        "libpolys-4-4-1.dll",
        "libSingular-4-4-1.dll",
        "libomalloc-0-9-6.dll",
        "libsingular_resources-4-4-1.dll",
        "libntl-45.dll",
        "libgivaro-9.dll",
        "libgf2x-3.dll",
    )
]
env = dict(os.environ, PATH=str(tc / "bin") + os.pathsep + os.environ["PATH"])
env.pop("PYTHONHOME", None)
env.pop("PYTHONPATH", None)
directives = "auto_pickle=False,autotestdict=False,binding=True,c_api_binop_methods=True,cdivision=True,cpow=True,embedsignature=True,fast_getattr=True"
pyx = dest / "sage/libs/singular/singular.pyx"
pyx.parent.mkdir(parents=True, exist_ok=True)
original = src / "sage/libs/singular/singular.pyx"
text = (
    original.read_text(encoding="utf-8")
    .replace(
        "cdef long c\n    cdef int e\n    cdef object a",
        "cdef intptr_t c\n    cdef int e\n    cdef object a",
    )
    .replace("c = <long>p_GetCoeff(", "c = <intptr_t>p_GetCoeff(")
)
pyx.write_text(text, encoding="utf-8")
code = dest / "singular.cpp"
pyd = dest / "singular.cp314-mingw_x86_64_ucrt_gnu.pyd"
sp.run(
    [
        tc / "bin/python.exe",
        "-I",
        "-B",
        "-c",
        "import sys; sys.path.insert(0,sys.argv.pop(1)); from Cython.Compiler.Main import setuptools_main;sys.path.pop(0);setuptools_main()",
        site,
        "-3",
        "--cplus",
        "--module-name",
        "sage.libs.singular.singular",
        "-I",
        src,
        "-I",
        site,
        "--embed-positions",
        "-X",
        directives,
        "-o",
        code,
        pyx.relative_to(dest),
    ],
    cwd=dest,
    env=env,
    check=True,
)
sp.run(
    [
        tc / "bin/g++.exe",
        "-std=c++17",
        "-O1",
        "-g0",
        "-DNDEBUG",
        "-DSING_NDEBUG",
        "-DOM_NDEBUG",
        "-fno-strict-aliasing",
        "-fwrapv",
        "-shared",
        "-Wl,--no-insert-timestamp",
        # Pin only the preferred base to keep output independent of the build directory.
        # The PE relocation section and dynamic address randomization remain enabled.
        "-Wl,--image-base,0x29C290000",
        "-s",
        *["-I" + str(p) for p in includes],
        code,
        *libs,
        "-o",
        pyd,
    ],
    cwd=dest,
    env=env,
    check=True,
)
print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd)
