"""Verify the archived upstream RC, extract privately, and restore native CPython.

Use alongside bootstrap.py with stock Python 3.12+, pefile and 7-Zip.
The destination must be new. This prepares the 11.0.rc0 base, before
applying the selected Sage source overlay, rebuilding extensions and testing.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import pefile
from bootstrap import ensure, isolated

# Fixed bootstrap package. Its version is independent of the requested source.
BASE_DIST_VERSION = "11.0rc0"
ASSET = "SageMath-11.0.rc0-win64-portable.7z"
URL = ("https://github.com/liyiliuxingyu/sagemath-windows-build/releases/download/"
       "mingw64-sage-11.0rc0-2026-12-16/" + ASSET)
SHA256 = "2aefc852ae6a127138e5f5ca0bef27b1fa411922f3b8562e6af763143a20e6d3"
SIZE = 1258558451
ROOT = "SageMath-11.0.rc0-win64"
PYLIB = Path("lib/python3.14")


def find_archiver(explicit):
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(explicit)
        return explicit.resolve()
    for exe in ("7z.exe", "7zz.exe", "7za.exe"):
        path = shutil.which(exe)
        if path:
            return Path(path)
    import winreg
    roots = [Path(os.environ["ProgramFiles"]) / "7-Zip"]
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\7-Zip") as key:
                roots.append(Path(winreg.QueryValueEx(key, "Path")[0]))
        except OSError:
            pass
    for d in roots:
        if (d / "7z.exe").is_file():
            return d / "7z.exe"
    raise FileNotFoundError("Install 7-Zip, or pass --sevenzip PATH")


def dependencies(path):
    with pefile.PE(str(path), fast_load=True) as pe:
        if pe.FILE_HEADER.Machine != 0x8664:
            raise RuntimeError(f"Expected AMD64 PE: {path}")
        pe.parse_data_directories(directories=[1, 13])
        for kind in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for e in getattr(pe, kind, ()):
                name = e.dll.decode("ascii")
                if Path(name).name != name or name.lower() in ("cygwin1.dll", "msys-2.0.dll"):
                    raise RuntimeError(f"Unexpected import {name} in {path}")
                yield name


def repair(root, toolchain):
    bindir = root / "bin"
    source = toolchain / "bin"
    # Drop the unused, superseded tree only in this newly extracted archive.
    backup = root / "share/gap-mingw-old"
    if backup.is_dir() and backup.resolve().is_relative_to(root.resolve()) and not backup.is_junction():
        shutil.rmtree(backup)
    # Remove the developer-machine venv reference and redundant executables.
    (root / "pyvenv.cfg").unlink(missing_ok=True)
    for exe in ("python", "python3", "python3.14", "pythonw", "python3w", "python3.14w"):
        name = exe + ".exe"
        (root / name).unlink(missing_ok=True)
        shutil.copy2(source / name, bindir / name)
    shutil.copy2(source / "libpython3.14.dll", bindir / "libpython3.14.dll")
    # Preserve the RC's Sage installation and compiled packages.
    ignore = shutil.ignore_patterns("site-packages", "__pycache__", "test", "*.pyc")
    shutil.copytree(toolchain / PYLIB, root / PYLIB, dirs_exist_ok=True, ignore=ignore)
    for rel in ("lib/tcl8", "lib/tcl8.6", "lib/tk8.6", "lib/itcl4.3.7"):
        shutil.copytree(toolchain / rel, root / rel, dirs_exist_ok=True)
    pending = list((root / PYLIB / "lib-dynload").glob("*.pyd"))
    pending += [bindir / "python3.exe", bindir / "libpython3.14.dll"]
    seen = set()
    added = []
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        seen.add(item)
        for dll in dependencies(item):
            target = bindir / dll
            if not target.exists() and (source / dll).is_file():
                shutil.copy2(source / dll, target)
                added.append(dll)
            if target.is_file():
                pending.append(target)
    print("Copied Python dependencies:", sorted(added), flush=True)
    for license_dir in ("python3.14", "openssl", "libffi", "bzip2", "sqlite", "xz",
                        "zstd", "mpdecimal", "libwinpthread", "expat", "ncurses"):
        rel = Path("share/licenses") / license_dir
        if (toolchain / rel).is_dir():
            shutil.copytree(toolchain / rel, root / rel, dirs_exist_ok=True)
    # A generated Windows launcher embedded the original builder's prefix.
    # Use relocated .bat files instead of a stale executable.
    (bindir / "sage.exe").unlink(missing_ok=True)
    for filename, opt in (("sage.bat", "-P -m sage.cli "), ("python.bat", "")):
        bat = ('@echo off\nsetlocal\n'
               'set "PATH=%~dp0bin;%~dp0lib;%PATH%"\n'
               'set "PYTHONHOME="\nset "PYTHONPATH="\n'
               'set "PYTHONNOUSERSITE=1"\nset "PYTHONUTF8=1"\n'
               '"%~dp0bin\\python3.exe" ' + opt + '%*\nexit /b %errorlevel%\n')
        (root/filename).write_text(bat, encoding="ascii", newline="\r\n")


def probe(root):
    env = isolated(root)
    with tempfile.TemporaryDirectory(dir=root.parent) as cache:
        env["DOT_SAGE"] = str(Path(cache) / "sage")
        env["MPLCONFIGDIR"] = str(Path(cache) / "matplotlib")
        env["HOME"] = env["USERPROFILE"] = cache
        check = r"""
import sys, pathlib, os, ssl, sqlite3, ctypes, bz2, lzma, decimal, zlib, tkinter
from compression import zstd
import sysconfig, multiprocessing, importlib
assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()
assert sys.prefix == sys.base_prefix
assert sys.version_info[:3] == (3,14,11)
assert 'mingw_x86_64_ucrt_gnu' in sysconfig.get_config_var('EXT_SUFFIX')
assert sqlite3.connect(':memory:').execute('select 6*7').fetchone() == (42,)
assert zstd.decompress(zstd.compress(b'abc')) == b'abc'
assert tkinter.Tcl().eval('expr {6 * 7}') == '42'
extensions = list((pathlib.Path(sys.prefix) / 'lib/python3.14/lib-dynload').glob('*.pyd'))
assert len(extensions) == 71, len(extensions)
for extension in extensions:
    importlib.import_module(extension.name.split('.', 1)[0])
print('Imported', len(extensions), 'CPython extensions.')
print(sys.version, sys.prefix, ssl.OPENSSL_VERSION)
import sage.version
print('Sage base:', sage.version.version)
from sage.all import ZZ, matrix
assert matrix(ZZ, [[1, 2], [3, 4]]).det() == -2
"""
        subprocess.run([root / "bin/python3.exe", "-I", "-B", "-c", check, root],
                       check=True, env=env, cwd=cache)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path, default=Path("work/native.7z"))
    ap.add_argument("--toolchain", type=Path, default=Path("work/ucrt/ucrt64"))
    ap.add_argument("--dest", type=Path, required=True)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--sevenzip", type=Path)
    args = ap.parse_args()
    dest = args.dest.resolve()
    if dest.exists():
        raise FileExistsError(f"Choose a fresh destination: {dest}")
    toolchain, archive = args.toolchain.resolve(), args.archive.resolve()
    if not (toolchain / PYLIB / "os.py").is_file():
        raise FileNotFoundError("Run bootstrap.py to provision CPython first")
    exe = find_archiver(args.sevenzip)
    ensure(archive, SHA256, SIZE, [URL], args.offline)
    print("Verified", archive, SHA256, flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="bundle-") as tmp:
        subprocess.run([exe, "x", "-y", "-bsp0", "-o" + tmp, archive], check=True)
        root = Path(tmp) / ROOT
        repair(root, toolchain)
        root.rename(dest)
    probe(dest)
    print("Prepared", dest, flush=True)


if __name__ == "__main__":
    main()
