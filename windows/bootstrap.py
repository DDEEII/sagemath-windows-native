"""Restore the native Win64 build toolchain from ucrt64.lock.json.

Run from the project root using stock Python 3.11+ with zstandard.
The cache is checked on every run. --offline forbids all network access.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

REPOS = ("https://repo.msys2.org/mingw/ucrt64/",
         "https://mirror.msys2.org/mingw/ucrt64/")
LOCK_PATH = Path(__file__).resolve().with_name("ucrt64.lock.json")


def digest(filename):
    with filename.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def ensure(path, expected, size, urls, offline=False):
    """Reuse a checked cache file or download, hash and atomically publish it."""
    def matches(p):
        return p.is_file() and p.stat().st_size == size and digest(p) == expected
    if matches(path):
        return
    if offline:
        raise RuntimeError(f"Offline cache missing or corrupt: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    failures = []
    for url in urls:
        tmp = None
        print("Downloading", url, flush=True)
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                with urllib.request.urlopen(url, timeout=90) as stream:
                    shutil.copyfileobj(stream, f, length=2**20)
            if not matches(tmp):
                raise ValueError(f"Wrong size or SHA-256 for {url}")
            os.replace(tmp, path)
            return
        except (OSError, ValueError) as exc:
            failures.append(str(exc))
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    raise RuntimeError(f"Unable to obtain {path}: {failures}")


def unpack(archive, prefix):
    # Only the locked MSYS2 packages are handed to the Windows archiver.
    tar = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
    if tar.is_file():
        p = subprocess.run([tar, "-xf", archive, "ucrt64/"], cwd=prefix,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode == 0:
            return
    import zstandard
    with archive.open("rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as t:
            for entry in t:
                if not entry.isfile() or not entry.name.startswith("ucrt64/"):
                    continue
                path = prefix / entry.name
                if not path.resolve().is_relative_to((prefix / "ucrt64").resolve()):
                    raise ValueError(f"Unexpected filename {entry.name}")
                path.parent.mkdir(exist_ok=True, parents=True)
                with t.extractfile(entry) as data, path.open("wb") as out:
                    shutil.copyfileobj(data, out)


def isolated(prefix):
    env = dict(os.environ)
    root = Path(os.environ["SystemRoot"])
    env["PATH"] = os.pathsep.join(map(str, [prefix / "bin", prefix / "lib", root / "System32", root]))
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "VIRTUAL_ENV",
                 "CONDA_PREFIX", "SAGE_ROOT", "SAGE_LOCAL", "SAGE_SRC"):
        env.pop(name, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    return env


def probe(toolchain):
    env = isolated(toolchain)
    for exe in ("gcc", "g++", "gfortran"):
        target = subprocess.check_output([toolchain / "bin" / (exe + ".exe"), "-dumpmachine"],
                                         env=env, text=True).strip()
        if target != "x86_64-w64-mingw32":
            raise RuntimeError(f"Unexpected compiler target: {target}")
    subprocess.run([toolchain / "bin/python.exe", "-I", "-B", "-c",
                    "import sys,sysconfig,ssl,ctypes,Cython,cysignals,gmpy2,memory_allocator;"
                    "assert sys.version_info[:3] == (3,14,11);"
                    "assert 'mingw_x86_64_ucrt_gnu' in sysconfig.get_config_var('EXT_SUFFIX');"
                    "print(sys.version,sys.prefix)"], check=True, env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=LOCK_PATH)
    parser.add_argument("--cache", type=Path, default=Path("work/ucrt/cache"))
    parser.add_argument("--prefix", type=Path, default=Path("work/ucrt"),
                        help="Parent directory for ucrt64/ and its state files")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--jobs", type=int, default=5)
    parser.add_argument("--force", action="store_true", help="Unpack all packages again")
    args = parser.parse_args()
    prefix, cache = args.prefix.resolve(), args.cache.resolve()
    packages = json.loads(args.lock.read_text(encoding="utf8"))["packages"]
    state = prefix / ".ucrt64-installed"
    state.mkdir(parents=True, exist_ok=True)
    reuse = (prefix / "ucrt64/bin/python.exe").is_file() and not args.force

    def provision(p):
        name = p["filename"]
        if Path(name).name != name:
            raise ValueError(name)
        blob = cache / name
        ensure(blob, p["sha256"], p["size"], [r + name for r in REPOS], args.offline)
        flag = state / (name + ".ok")
        if reuse and flag.is_file() and flag.read_text() == p["sha256"]:
            return 0
        unpack(blob, prefix)
        flag.write_text(p["sha256"])
        return 1

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        count = sum(pool.map(provision, packages))
    print(f"Checked {len(packages)} UCRT64 packages, extracted {count}.", flush=True)
    probe(prefix / "ucrt64")


if __name__ == "__main__":
    main()
