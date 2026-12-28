"""Add native UCRT64 JupyterLab 4, Notebook 7 and the Sage kernel to SageMath.

Run with Python 3.14 or with Python 3.10+ and the zstandard package.
Use manifest.json next to this script, or specify --manifest. Files in
--staging/cache can be reused with --offline. Packages are extracted to a
fresh temporary directory each run. No global installation or registration.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request


def fetch(row, cache, offline):
    name = row["file"]
    if not re.fullmatch(r"mingw-w64-ucrt-x86_64-[a-zA-Z0-9_.+~-]+\.pkg\.tar\.zst", name):
        raise ValueError(f"Unexpected UCRT64 package name {name!r}")
    sha = row["sha256"].lower()
    if not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise ValueError(f"Invalid SHA256 for {name}")
    dest = cache / name
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
        return dest
    if offline:
        raise ValueError(f"Missing or invalid cached archive {dest}")
    for mirror in ("repo.msys2.org", "mirror.msys2.org", "repo.msys2.org"):
        try:
            url = f"https://{mirror}/mingw/ucrt64/{name}"
            with urllib.request.urlopen(url, timeout=60) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"SHA256 mismatch at {url}")
            if dest.is_symlink():
                raise ValueError(f"Unexpected link at {dest}")
            dest.write_bytes(data)
            return dest
        except (OSError, urllib.error.URLError, ValueError) as exc:
            last_error = exc
    raise RuntimeError(f"Could not obtain {name}") from last_error


def extract(archive, stage):
    with ExitStack() as stack:
        try:
            from compression import zstd
        except ImportError:
            try:
                import zstandard
            except ImportError as exc:
                raise RuntimeError("Use Python 3.14 or install zstandard") from exc
            stream = stack.enter_context(zstandard.ZstdDecompressor().stream_reader(archive.open("rb")))
        else:
            stream = stack.enter_context(zstd.open(archive, "rb"))
        files = stack.enter_context(tarfile.open(fileobj=stream, mode="r|"))
        for entry in files:
            if not entry.isfile() or not entry.name.startswith("ucrt64/"):
                continue
            rel = PurePosixPath(entry.name).relative_to("ucrt64")
            if "__pycache__" in rel.parts:
                continue
            dest = stage.joinpath(*rel.parts)
            if ":" in entry.name or "\\" in entry.name or not dest.resolve().is_relative_to(stage):
                raise ValueError(f"Unsafe archive member {entry.name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = files.extractfile(entry).read()
            if dest.exists() and dest.read_bytes() != data:
                raise ValueError(f"Package collision at {entry.name}")
            dest.write_bytes(data)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")


def configure(stage, site, manifest):
    kernel = stage / "share/jupyter/kernels/sagemath"
    version_file = site / "sage/version.py"
    match = re.search(r"^version\s*=\s*['\x22]([\w.\-]+)", version_file.read_text(encoding="utf-8"), re.M)
    if not match:
        raise ValueError(f"Missing version in {version_file}")
    write_json(kernel / "kernel.json", {
        "argv": ["python3", "-m", "sage.repl.ipython_kernel", "-f", "{connection_file}"],
        "display_name": "SageMath " + match.group(1),
        "language": "sage",
        "metadata": {"debugger": True},
    })
    for logo in (site / "sage/repl/ipython_kernel/kernel_spec").glob("logo*"):
        shutil.copyfile(logo, kernel / logo.name)
    write_json(stage / "etc/jupyter/jupyter_server_config.json", {
        "MappingKernelManager": {"default_kernel_name": "sagemath"},
        "ServerApp": {"ip": "127.0.0.1"},
    })
    folder = stage / "share/sage"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(manifest, folder / "jupyter-packages.json")


def install(stage, target, dry_run):
    pending, conflicts = [], []
    for source in stage.rglob("*"):
        if not source.is_file():
            continue
        dest = target / source.relative_to(stage)
        if not dest.resolve().is_relative_to(target):
            raise ValueError(f"Path escapes runtime directory: {dest}")
        if dest.exists():
            if dest.is_file() and source.read_bytes() == dest.read_bytes():
                continue
            if dest.is_file() and dest.suffix == ".json":
                try:
                    if json.loads(source.read_bytes()) == json.loads(dest.read_bytes()):
                        continue
                except (ValueError, UnicodeError):
                    pass
            conflicts.append(str(dest))
        else:
            pending.append((source, dest))
    if conflicts:
        raise SystemExit("Refusing to overwrite changed files:\n" + "\n".join(conflicts))
    print(f"{len(pending)} new files ({sum(src.stat().st_size for src, _ in pending)} bytes)")
    if not dry_run:
        for source, dest in pending:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        print("JupyterLab, Notebook and the SageMath kernel are installed.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--runtime", required=True, type=Path, help="SageMath UCRT64 Python 3.14 prefix")
    cli.add_argument("--manifest", type=Path, default=Path(__file__).with_name("manifest.json"))
    cli.add_argument("--staging", type=Path, help="Work directory with a reusable cache subdirectory")
    cli.add_argument("--offline", action="store_true", help="Use previously cached packages only")
    cli.add_argument("--dry-run", action="store_true", help="Check without modifying the runtime")
    args = cli.parse_args()
    target = args.runtime.resolve(strict=True)
    site = target / "lib/python3.14/site-packages"
    if not (target / "bin/python3.exe").is_file() or not (site / "sage/version.py").is_file():
        cli.error("Expected a SageMath UCRT64 Python 3.14 runtime")
    entries = json.loads(args.manifest.read_text(encoding="utf-8"))
    if len(entries) != len({r["file"] for r in entries}):
        cli.error("Duplicate manifest archive")
    if not {"python-ipykernel", "python-jupyterlab", "python-jupyter_notebook"} <= {r["package"] for r in entries}:
        cli.error("Incomplete Jupyter manifest")
    if args.staging:
        args.staging.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sage-jupyter-", dir=args.staging) as temp:
        stage = Path(temp).resolve() / "stage"
        cache = (args.staging or stage.parent) / "cache"
        cache.mkdir(exist_ok=True)
        with ThreadPoolExecutor(max_workers=8) as pool:
            archives = list(pool.map(lambda row: fetch(row, cache, args.offline), entries))
        for archive in archives:
            extract(archive, stage)
        print(f"Verified and extracted {len(entries)} UCRT64 packages")
        configure(stage, site, args.manifest)
        install(stage, target, args.dry_run)


if __name__ == "__main__":
    main()
