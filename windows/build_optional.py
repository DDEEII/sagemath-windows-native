"""Build the two optional lib interfaces for the Sage UCRT x64 portable runtime.

Use an external Python 3.12+ with zstandard, Git and the prepared UCRT64
toolchain. The prefix directory contains a runtime overlay with relative paths.
Copy it onto the runtime and set coxeter3_enabled = sirocco_enabled = 1 in
sage/config.py after validation. All compiler and Cython calls are isolated.
"""
from pathlib import Path
from sage_version import SOURCE, component_args
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import os
import shutil
import subprocess
import tarfile
import urllib.request
import zstandard

COX = "coxeter-8ac9c71723c8ca57a836d6381aed125261e44e9e.tar.bz2"
SIROCCO = "mingw-w64-ucrt-x86_64-sirocco-2.1.1-1-any.pkg.tar.zst"
COX_SHA = "659e13317716148a70fee53c8555e494931b7820f41a1627f735c4c753ac1268"
SIROCCO_SHA = "27f65709528809ed7205b710a11bfc866da1d7ab881025f002ff41182a403830"
SITE = Path("lib/python3.14/site-packages")


def download(url, path, sha):
    if not path.exists():
        if os.environ.get("SAGE_WINDOWS_OFFLINE") == "1":
            raise RuntimeError(f"Offline cache missing or invalid: {path}")
        data = urllib.request.urlopen(url, timeout=45).read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise RuntimeError("checksum failure: " + url)
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise RuntimeError("checksum failure: " + str(path))


def build(source, runtime, toolchain, dest, jobs):
    src, site = source / "src", runtime / SITE
    bindir, tcbin = runtime / "bin", toolchain / "bin"
    prefix = dest / "prefix"
    obj = dest / "obj"
    obj.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PATH=os.pathsep.join([str(tcbin), os.environ["PATH"]]))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)

    def run(*cmd, cwd=src):
        subprocess.run(cmd, cwd=cwd, env=env, check=True)

    download("https://repo.msys2.org/mingw/ucrt64/" + SIROCCO,
             dest / "sirocco.tar.zst", SIROCCO_SHA)
    download("https://mirrors.mit.edu/sage/spkg/upstream/coxeter3/" + COX,
             dest / "coxeter.tar.bz2", COX_SHA)
    with (dest / "sirocco.tar.zst").open("rb") as f:
        with zstandard.ZstdDecompressor().stream_reader(f) as s:
            with tarfile.open(fileobj=s, mode="r|") as t:
                for member in t:
                    if member.isfile() and member.name.startswith("ucrt64/"):
                        t.extract(member, dest, filter="data")
    with tarfile.open(dest / "coxeter.tar.bz2") as t:
        t.extractall(dest / "coxeter", filter="data")
    cox, sir = dest / "coxeter", dest / "ucrt64"
    for item in ("sage.h", "sage.cpp", "test.input", "test.output.expected"):
        (cox / item).unlink(missing_ok=True)
    for patch in sorted((source / "build/pkgs/coxeter3/patches").glob("*.patch")):
        run("git", "apply", "--whitespace=nowarn", patch, cwd=cox)
    for folder in ("messages", "headers", "coxeter_matrices"):
        shutil.copytree(cox / folder, prefix / "coxeter" / folder, dirs_exist_ok=True)
    shutil.copytree(sir / "share/licenses/sirocco", prefix / "share/licenses/sirocco", dirs_exist_ok=True)
    coxlic = prefix / "share/licenses/coxeter"
    coxlic.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(cox / "main.cpp", coxlic / "main.cpp")
    # Keep the auxiliary files relocatable. The portable Sage launcher sets
    # SAGE_LOCAL to its own directory. Python may also set SAGE_ROOT only.
    header = cox / "directories.h"
    text = header.read_text().replace("namespace directories {", """#include <string>
#include <cstdlib>
namespace directories {
  inline std::string sage_root() {
    const char* root = std::getenv("SAGE_LOCAL");
    if (!root || !*root) root = std::getenv("SAGE_ROOT");
    return root && *root ? root : ".";
  }""")
    for key in ("COXMATRIX_DIR", "HEADER_DIR", "MESSAGE_DIR"):
        text = text.replace("const char* const " + key + ' = "@SAGE_LOCAL@',
                            "const std::string " + key + '_PATH = sage_root() + "')
    text = text.replace("\n};", """
  const char* const COXMATRIX_DIR = COXMATRIX_DIR_PATH.c_str();
  const char* const HEADER_DIR = HEADER_DIR_PATH.c_str();
  const char* const MESSAGE_DIR = MESSAGE_DIR_PATH.c_str();
};""")
    header.write_text(text)
    includes = [dest, sir / "include", toolchain / "include/python3.14",
                site / "cysignals", site / "numpy/_core/include", src]
    includes += [src / "sage" / name for name in
                 ("cpython", "ext", "libs/flint", "libs/ntl", "rings", "rings/finite_rings")]
    directives = ("auto_pickle=False,autotestdict=False,binding=True,"
                  "c_api_binop_methods=True,cdivision=True,cpow=True,"
                  "embedsignature=True,fast_getattr=True")
    compiler = [tcbin / "g++.exe", "-std=gnu++17", "-O2", "-g0", "-DNDEBUG",
                "-fno-strict-aliasing", "-Wno-register", "-Wno-deprecated-declarations"]
    for root, target in ((source, "sage-source"), (dest, "build/optional"),
                         (runtime, "runtime"), (toolchain, "build/ucrt/ucrt64")):
        for spelling in dict.fromkeys((str(root), root.as_posix())):
            compiler.append(f"-ffile-prefix-map={spelling}={target}")

    # The historical library uses 32-bit unsigned long on Win64 and returns
    # zero for finite group orders which exceed that type. Recover the exact
    # classical order with Sage integers in the wrapper only on overflow.
    wrapper = Path("sage/libs/coxeter3/coxeter.pyx")
    patched = prefix / SITE / wrapper
    patched.parent.mkdir(parents=True, exist_ok=True)
    old = "            return Integer(self.x.order())"
    new = """            order = Integer(self.x.order())
            if order:
                return order
            # Coxeter3 uses zero as a finite-size overflow indicator.
            # On Windows long is only 32 bits, so A12 already needs this.
            from math import factorial
            n = int(self.rank())
            name = self.cartan_type.type()
            if name == 'A':
                return Integer(factorial(n + 1))
            if name in ('B', 'C', 'D'):
                return Integer(factorial(n)) << (n - (name == 'D'))
            raise OverflowError('Coxeter3 could not represent this group order')"""
    data = (src / wrapper).read_text(encoding="utf-8")
    if old not in data and new not in data:
        raise RuntimeError("Unsupported Coxeter3 order implementation")
    patched.write_text(data.replace(old, new), encoding="utf-8", newline="\n")

    def extension(module, libs):
        code = obj / (module.rsplit(".", 1)[-1] + ".cpp")
        modulepath = Path(*module.split("."))
        pyd = (prefix / SITE / modulepath).with_suffix(".cp314-mingw_x86_64_ucrt_gnu.pyd")
        pyd.parent.mkdir(exist_ok=True, parents=True)
        # Cython embeds source and inline declaration names in docstrings
        # before GCC sees the file. Keep the patched wrapper and declarations
        # under one root so that these paths are relative as well.
        cython_root = src
        if module.endswith(".coxeter"):
            cython_root = obj / "cython"
            for rel in (wrapper, wrapper.with_suffix(".pxd"), wrapper.with_name("decl.pxd"),
                        Path("sage/structure/sage_object.pxd"), Path("sage/cpython/string.pxd")):
                (cython_root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(patched if rel == wrapper else src / rel, cython_root / rel)
        run(tcbin / "python.exe", "-I", "-B", "-c",
            "import sys; sys.path.insert(0,sys.argv.pop(1)); "
            "from Cython.Compiler.Main import setuptools_main; "
            "sys.path.pop(0); setuptools_main()",
            site, "-3", "--cplus", "--module-name", module, "-I", ".",
            "--embed-positions", "-X", directives, "-o", code,
            modulepath.with_suffix(".pyx").as_posix(), cwd=cython_root)
        run(*compiler, "-shared", "-Wl,--no-insert-timestamp", "-s",
            *["-I" + str(p) for p in includes], code, *libs,
            bindir / "libpython3.14.dll", "-o", pyd)
        imports = subprocess.check_output([tcbin / "objdump.exe", "-p", pyd], env=env)
        if b"msys-2.0.dll" in imports.lower() or b"cygwin1.dll" in imports.lower():
            raise RuntimeError("Unexpected dependency on POSIX emulation")
        print(hashlib.sha256(pyd.read_bytes()).hexdigest(), pyd.name, flush=True)

    def compile_coxeter(path):
        target = obj / ("cox-" + path.stem + ".o")
        run(*compiler, "-c", path, "-o", target, cwd=cox)
        return target

    files = sorted(p for p in cox.glob("*.cpp") if p.name != "main.cpp")
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        sirocco = pool.submit(extension, "sage.libs.sirocco",
                              [sir / "lib/libsirocco.a", bindir / "libmpfr-6.dll",
                               bindir / "libgmp-10.dll"])
        objects = list(pool.map(compile_coxeter, files))
        sirocco.result()
    extension("sage.libs.coxeter3.coxeter", objects)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--runtime", type=Path, default=None)
    parser.add_argument("--toolchain", type=Path, default=Path("work/ucrt/ucrt64"))
    parser.add_argument("--dest", type=Path, default=Path("work/optional"))
    parser.add_argument("--jobs", type=int, default=3)
    build(**{k: v.resolve() if isinstance(v, Path) else v for k, v in vars(component_args(parser)).items()})
