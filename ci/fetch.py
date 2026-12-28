"""Fetch and verify the inputs to the Windows build and its development headers.

Run with host Python 3.12+, Git and zstandard (stdlib compression.zstd on
3.14+). Use --cache-only to stop after fetching the archives and checkout.
Use --offline to reuse a cache without attempting any network requests.
The UCRT64 prefix is private to WORK. No machine-wide installation is made.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

BLOCK = 1024 * 1024
MSYS = "https://repo.msys2.org/mingw/ucrt64/"
PARI = "https://pari.math.u-bordeaux.fr/pub/pari/"
SINGULAR = "https://github.com/Singular/Singular.git"
SOURCE_DIRS = ("Singular", "kernel", "factory", "libpolys", "omalloc", "resources")
# Script libraries and finite-field tables are runtime data in native.7z.
OMITTED = ("Singular/LIB", "factory/gftables")
HEADERS = Path(__file__).resolve().parent / "headers/sources.json"
HOSTS = {
    "repo.msys2.org", "mirror.msys2.org", "github.com", "codeload.github.com",
    "files.pythonhosted.org", "conda.anaconda.org", "users.cecs.anu.edu.au",
    "caagt.ugent.be", "pallini.di.uniroma1.it", "pari.math.u-bordeaux.fr",
    "mirrors.mit.edu", "www.fftw.org", "sites.math.rutgers.edu", "sourceforge.net",
    "gitlab.com", "gitlab.inria.fr",
}
INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f]|[ .]$')
DEVICE = re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])(?: *\.|$)", re.I)
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}


def parts(name):
    """Reject both POSIX traversal and unsafe Windows path spellings on all hosts."""
    items = name.split("/")
    if any(x in ("", ".", "..") or INVALID.search(x) or DEVICE.match(x) for x in items):
        raise ValueError(f"Invalid relative Windows path {name!r}")
    return items


def reject_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Refusing link or reparse point at {path}")


def under(root, name):
    path = root
    for item in parts(name):
        path /= item
        reject_link(path)
    return path


def trusted(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in HOSTS or not parsed.path.startswith("/"):
        raise ValueError(f"Unrecognized source URL {url!r}")
    return url


def sources(url):
    trusted(url)
    if url == PARI + "unix/pari-2.17.1.tar.gz":
        # The release moved to the official historical directory.
        return [PARI + "OLD/2.17/pari-2.17.1.tar.gz",
                "https://mirrors.mit.edu/sage/spkg/upstream/pari/pari-2.17.1.tar.gz"]
    if url.startswith(MSYS):
        return [url, url.replace("repo.msys2.org", "mirror.msys2.org", 1)]
    return [url]


def add_headers(entries):
    """Five of the development archives are already inputs to earlier stages."""
    previous = {e["path"]: (e["sha256"], e["bytes"]) for e in entries}
    for spec in json.loads(HEADERS.read_text(encoding="utf-8")):
        filename = spec["archive"]
        if len(parts(filename)) != 1:
            raise ValueError(f"Invalid development archive name {filename}")
        if "existing" in spec:
            if previous.get(spec["existing"]) != (spec["sha256"], spec["bytes"]):
                raise ValueError(f"Development archive lock mismatch for {filename}")
            continue
        url, *alternatives = spec["urls"]
        entries.append({
            "stage": "compile", "path": "fullcc/full-deps/cache/" + filename,
            "url": url, "alternatives": [trusted(u) for u in alternatives],
            "sha256": spec["sha256"], "bytes": spec["bytes"],
        })


def load_locks(source, include_headers=True):
    def read(name):
        return json.loads((source / "windows" / name).read_text(encoding="utf-8-sig"))

    lock = read("windows-cache.json")
    entries = lock["archives"]
    if include_headers:
        add_headers(entries)
    seen = set()
    for item in entries:
        key = item["path"].casefold()
        parts(item["path"])
        if key in seen or item["stage"] not in {"bootstrap", "runtime", "install", "compile"}:
            raise ValueError(f"Duplicate or invalid archive entry {key}")
        seen.add(key)
        if not re.fullmatch("[a-f0-9]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] < 1:
            raise ValueError(f"Invalid archive hash or size for {key}")
        trusted(item["url"])
    git = lock["singular"]
    if (git["url"] != SINGULAR or git["path"] != "ginac/Singular"
            or not re.fullmatch("[a-f0-9]{40}", git["commit"])
            or not re.fullmatch("Release-[0-9-]+", git["tag"])):
        raise ValueError("Invalid Singular checkout specification")
    pkgs = read("ucrt64.lock.json")["packages"]
    needed = {("ucrt/cache/" + p["filename"], p["sha256"], p["size"]) for p in pkgs}
    listed = {(p["path"], p["sha256"], p["bytes"]) for p in entries if p["stage"] == "bootstrap"}
    if not needed or needed != listed or len(needed) != len(pkgs):
        raise ValueError("UCRT64 package list does not agree with windows-cache.json")
    hashes = {e["path"]: e["sha256"] for e in entries}
    for item in read("manifest.json"):
        if hashes.get("notebook/cache/" + item["file"]) != item["sha256"]:
            raise ValueError(f"Notebook lock mismatch for {item['file']}")
    for name, (_, expected) in read("cvxpy_sources.json").items():
        if hashes.get("cvxpy/" + name) != expected:
            raise ValueError(f"CVXPY lock mismatch for {name}")
    if not any(p["path"] == "native.7z" and p["stage"] == "runtime" for p in entries):
        raise ValueError("Missing runtime archive in windows-cache.json")
    return entries, git


class HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise ValueError("Refusing a redirect outside HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def matches(path, item):
    if not path.is_file() or path.stat().st_size != item["bytes"]:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"]


def transfer(url, part, size, opener):
    reject_link(part)
    if part.exists() and (not part.is_file() or part.stat().st_nlink != 1):
        raise ValueError(f"Unsafe partial download {part}")
    offset = part.stat().st_size if part.exists() else 0
    if offset >= size:
        part.unlink()
        offset = 0
    headers = {"User-Agent": "SageMath-Windows-build/1", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(trusted(url), headers=headers)
    with opener.open(request, timeout=90) as response:
        if response.status == 206:
            if response.headers.get("Content-Range") != f"bytes {offset}-{size-1}/{size}":
                part.unlink(missing_ok=True)
                raise ValueError("Invalid Content-Range")
        elif response.status == 200:
            # Some servers ignore Range. Start over and never append a full reply.
            offset = 0
        else:
            raise ValueError(f"Unexpected HTTP status {response.status}")
        length = response.headers.get("Content-Length")
        if length is not None and int(length) != size - offset:
            raise ValueError("Unexpected HTTP response size")
        with part.open("ab" if offset else "wb") as out:
            while chunk := response.read(BLOCK):
                offset += len(chunk)
                if offset > size:
                    raise ValueError("Archive exceeds locked size")
                out.write(chunk)
    if offset != size:
        raise OSError(f"Interrupted after {offset} of {size} bytes")


def ensure(work, item, offline=False, attempts=4, opener=None):
    path = under(work, item["path"])
    if matches(path, item):
        return False
    if offline:
        raise RuntimeError(f"Missing or corrupt offline archive {path}")
    path.parent.mkdir(exist_ok=True, parents=True)
    part = under(work, item["path"] + ".part")
    urls = sources(item["url"]) + item.get("alternatives", [])
    opener = opener or urllib.request.build_opener(HTTPSOnly())
    for attempt in range(attempts):
        try:
            if not matches(part, item):
                transfer(urls[attempt % len(urls)], part, item["bytes"], opener)
            if not matches(part, item):
                part.unlink(missing_ok=True)
                raise ValueError("SHA-256 mismatch")
            os.replace(part, path)
            print(f"Downloaded {item['path']}", flush=True)
            return True
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
                part.unlink(missing_ok=True)
            if attempt + 1 == attempts:
                raise RuntimeError(f"Could not fetch {item['path']} after {attempts} attempts: {exc}") from exc
            print(f"Retrying {item['path']} ({exc})", file=sys.stderr, flush=True)
            time.sleep(2**attempt)


def git(args, allow_fetch=False):
    cmd = ["git", "--no-optional-locks", "-c", "core.longpaths=true",
           "-c", "http.lowSpeedLimit=256", "-c", "http.lowSpeedTime=45",
           "-c", "http.version=HTTP/1.1", *args]
    env = {**os.environ, **GIT_ENV}
    if allow_fetch:
        env.pop("GIT_NO_LAZY_FETCH", None)
    # Let Git stop its own network subprocesses on timeout. Killing only the
    # Windows launcher can leave a pack writer holding the staging directory.
    return subprocess.check_output(cmd, env=env, timeout=None if allow_fetch else 180,
                                   text=True, encoding="utf-8", errors="replace").strip()


def verify_checkout(root, expected):
    if not under(root, ".git").is_dir():
        raise ValueError(f"Missing Git metadata at {root}")
    commit = git(["-C", root, "rev-parse", "HEAD"])
    if commit != expected or git(["-C", root, "status", "--porcelain=v1", "--untracked-files=all"]):
        raise ValueError(f"Incorrect commit or modified checkout at {root}. Preserve local edits and use a fresh --work.")


def verify_singular(root, expected):
    verify_checkout(root, expected)
    # git status intentionally ignores omitted sparse-checkout files.
    exclusions = [f":(exclude){name}" for name in OMITTED]
    tracked = git(["-C", root, "ls-files", "-t", "--", "COPYING", *SOURCE_DIRS, *exclusions]).splitlines()
    if any(line.startswith("S ") for line in tracked) or not all(
        under(root, name).is_dir() for name in SOURCE_DIRS
    ) or not under(root, "COPYING").is_file():
        raise ValueError(f"Incomplete Singular build sources at {root}")


def clone(stage, spec, sparse):
    # On a slow connection avoid downloading the large upstream test corpus.
    # Ordinary shallow checkout remains available on Git without partial clones.
    options = ["--filter=blob:none"] if sparse else []
    git(["clone", "--no-checkout", "--depth=1", "--single-branch", *options,
         "--branch", spec["tag"], "-c", "core.symlinks=false",
         "-c", "core.autocrlf=false", "-c", "core.longpaths=true",
         spec["url"], stage], allow_fetch=True)
    if git(["-C", stage, "rev-parse", "HEAD"]) != spec["commit"]:
        raise ValueError("Singular tag does not match the locked commit")
    if sparse:
        patterns = ["/*", "!/*/"] + [f"/{name}/" for name in SOURCE_DIRS]
        patterns.extend(f"!/{name}/" for name in OMITTED)
        git(["-C", stage, "sparse-checkout", "set", "--no-cone", *patterns], allow_fetch=True)
    git(["-C", stage, "checkout", "--detach", "--quiet", spec["commit"]], allow_fetch=True)
    verify_singular(stage, spec["commit"])


def checkout(work, spec, offline=False, attempts=4):
    dest = under(work, spec["path"])
    if dest.exists():
        verify_singular(dest, spec["commit"])
        return
    if offline:
        raise RuntimeError(f"Missing offline checkout {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(attempts):
        try:
            with tempfile.TemporaryDirectory(dir=dest.parent, prefix="git-") as tmp:
                stage = Path(tmp) / "Singular"
                clone(stage, spec, sparse=attempt % 2 == 0)
                stage.rename(dest)
                return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            if attempt + 1 == attempts:
                raise RuntimeError("Singular checkout failed") from exc
            print("Retrying Singular checkout", file=sys.stderr, flush=True)
            time.sleep(2**attempt)


def zstd_stream(file):
    try:
        from compression import zstd
        return zstd.ZstdFile(file)
    except ImportError:
        try:
            import zstandard
        except ImportError as exc:
            raise RuntimeError("Install zstandard in the host Python before provisioning UCRT64") from exc
        return zstandard.ZstdDecompressor().stream_reader(file)


def extract_package(tar, stage):
    """Extract only UCRT64 files in a private new directory, never symlinks.

    The toolchain has real archive hard links (including gcc.exe). Resolve
    them against regular files from this package only, after reading the tar.
    """
    normal = set()
    links = []
    for member in tar:
        name = member.name
        bits = parts(name)
        if bits[0] != "ucrt64":
            continue
        dest = under(stage, name)
        if member.isdir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        if len(bits) < 2:
            raise ValueError(f"Expected a UCRT64 path in {name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if member.islnk():
            parts(member.linkname)
            links.append((dest, member.linkname))
        elif member.isfile():
            with tar.extractfile(member) as data, dest.open("xb") as out:
                shutil.copyfileobj(data, out, BLOCK)
                if out.tell() != member.size:
                    raise ValueError(f"Truncated package member {name}")
            normal.add(name)
        else:
            raise ValueError(f"Unsupported archive entry {name}")
    for dest, target in links:
        if target not in normal:
            raise ValueError(f"Invalid hard-link target {target!r}")
        src = stage / target
        try:
            dest.hardlink_to(src)
        except FileExistsError:
            raise
        except OSError:
            with src.open("rb") as data, dest.open("xb") as out:
                shutil.copyfileobj(data, out, BLOCK)
    # Some MSYS2 metapackages intentionally contain only .PKGINFO.


def probe(prefix):
    env = dict(os.environ)
    system = Path(os.environ["SystemRoot"])
    env["PATH"] = os.pathsep.join(map(str, [prefix / "bin", prefix / "lib", system / "System32", system]))
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX",
                "SAGE_ROOT", "SAGE_LOCAL", "SAGE_SRC", "GCC_EXEC_PREFIX", "COMPILER_PATH",
                "LIBRARY_PATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "CPATH"):
        env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    for name in ("gcc", "g++", "gfortran"):
        target = subprocess.check_output([prefix / f"bin/{name}.exe", "-dumpmachine"],
                                         env=env, text=True, cwd=prefix, timeout=60).strip()
        if target != "x86_64-w64-mingw32":
            raise RuntimeError(f"Invalid compiler target {name} {target}")
    program = """
import pathlib, sys, sysconfig, ssl, ctypes, Cython, cysignals, gmpy2, memory_allocator
assert sys.version_info[:3] == (3, 14, 11)
assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()
assert 'mingw_x86_64_ucrt_gnu' in sysconfig.get_config_var('EXT_SUFFIX')
print(sys.version, sys.prefix)
"""
    subprocess.run([prefix / "bin/python.exe", "-I", "-B", "-c", program, prefix],
                   check=True, env=env, cwd=prefix, timeout=90)


def install(work, entries):
    if os.name != "nt":
        raise RuntimeError("UCRT64 installation requires native Windows. Use --cache-only for downloads.")
    folder = under(work, "ucrt")
    prefix = under(work, "ucrt/ucrt64")
    marker = under(work, "ucrt/.fetch-installed")
    packages = [e for e in entries if e["stage"] == "bootstrap"]
    key = hashlib.sha256("".join(i["sha256"] for i in packages).encode("ascii")).hexdigest()
    managed = marker.is_file() and marker.read_text(encoding="ascii").strip() == key
    if prefix.exists() and managed:
        try:
            probe(prefix)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            print("Reinstalling an incomplete managed toolchain", flush=True)
        else:
            print("UCRT64 toolchain already installed", flush=True)
            return
    if prefix.exists() and (not prefix.is_dir() or not managed):
        raise RuntimeError(f"Existing unmanaged toolchain at {prefix}. Use a fresh --work or --cache-only.")
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="tc-") as tmp:
        stage = Path(tmp)
        for i, entry in enumerate(packages, 1):
            archive = under(work, entry["path"])
            with archive.open("rb") as f, zstd_stream(f) as reader, tarfile.open(fileobj=reader, mode="r|") as tar:
                extract_package(tar, stage)
            if i % 20 == 0:
                print(f"Extracted {i}/{len(packages)} UCRT64 packages", flush=True)
        replacement = stage / "ucrt64"
        probe(replacement)
        old = stage / "old"
        if prefix.exists():
            prefix.rename(old)
        try:
            replacement.rename(prefix)
            probe(prefix)
            token = stage / "installed"
            token.write_text(key, encoding="ascii")
            os.replace(token, marker)
        except BaseException:
            if prefix.exists() and not replacement.exists():
                prefix.rename(replacement)
            if old.exists():
                old.rename(prefix)
            raise
    print(f"UCRT64 installed under {prefix}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Sage root containing windows/")
    parser.add_argument("--work", type=Path, required=True, help="Cache and build root")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cache-only", action="store_true")
    parser.add_argument("--bootstrap-only", action="store_true",
                        help="Skip the extra development headers when using a prebuilt extension archive")
    parser.add_argument("--jobs", type=int, default=5, choices=range(1, 17))
    parser.add_argument("--attempts", type=int, default=4, choices=range(1, 7))
    args = parser.parse_args(argv)
    entries, spec = load_locks(args.source.resolve(strict=True), not args.bootstrap_only)
    work = args.work.resolve()
    work.mkdir(exist_ok=True, parents=True)
    print(f"Checking {len(entries)} archives under {work}", flush=True)

    def fetch(item):
        return ensure(work, item, args.offline, args.attempts)

    with ThreadPoolExecutor(args.jobs) as pool:
        count = sum(pool.map(fetch, sorted(entries, key=lambda e: -e["bytes"])))
    print(f"Verified {len(entries)} archives, {sum(e['bytes'] for e in entries):,} bytes, "
          f"{count} downloaded", flush=True)
    checkout(work, spec, args.offline, args.attempts)
    print("Verified Singular", spec["commit"], flush=True)
    if not args.cache_only:
        install(work, entries)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, tarfile.TarError, subprocess.SubprocessError) as exc:
        sys.exit(f"Windows bootstrap failed: {exc}")
