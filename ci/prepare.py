"""Fetch exactly one verified Sage tag, apply the reviewed series and export a combined patch."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

PORT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PORT / "windows"))
from sage_version import source_info, write_json
from build import inspect_source, sha256


def git(repo, *args, env=None):
    return subprocess.check_output(
        ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-c", "core.symlinks=false",
         "-C", repo, *args], encoding="utf-8", env=dict(os.environ, GIT_TERMINAL_PROMPT="0", **(env or {}))
    ).strip()


def validate_series(directory):
    series = json.loads((directory / "series.json").read_bytes())
    files = sorted(p.name for p in directory.glob("*.patch"))
    if not files or files != [p["file"] for p in series]:
        raise ValueError("Missing, extra, repeated or unordered patch")
    for p in series:
        path = directory / p["file"]
        if not re.fullmatch(r"[0-9]{4}-[a-z0-9-]+\.patch", p["file"]) or path.is_symlink():
            raise ValueError("Invalid patch path")
        if (sha256(path) != p["sha256"] or not p["files"] or
                sum(line.startswith(b"diff --git ") for line in path.read_bytes().splitlines()) != p["files"]):
            raise ValueError(f"Review and update series.json for {path.name}")
    return series


def fetch(source, remote, version, commit):
    source.mkdir(parents=True, exist_ok=False)
    git(source, "init", "-q")
    for key in ("autocrlf", "symlinks", "longpaths"):
        git(source, "config", "core." + key, str(key == "longpaths").lower())
    for attempt in range(4):
        try:
            git(source, "fetch", "-q", "--no-tags", "--depth=1", "--", remote, "refs/tags/" + version)
            break
        except subprocess.CalledProcessError:
            if attempt == 3:
                raise
            time.sleep(3 * (2 ** attempt))
    if git(source, "rev-parse", "FETCH_HEAD^{commit}") != commit:
        raise ValueError("Upstream tag moved between detection and fetch")
    git(source, "checkout", "--quiet", "--detach", commit)
    if source_info(source)["sage_version"] != version:
        raise ValueError("Checked-out version is not the requested release")
    if (source / "windows").exists():
        raise ValueError("Upstream now owns windows/. Review integration before continuing.")


def apply(source, series, patch):
    for p in series:
        path = PORT / "patches" / p["file"]
        print(f"Applying {path.name}", flush=True)
        git(source, "apply", "--check", "--index", path)
        git(source, "apply", "--index", path)
    # Export only versioned files from HEAD, independent of the local index and ignored files.
    git(PORT, "archive", "--format=zip", "-o", patch.with_suffix(".zip"), "HEAD", "windows")
    with zipfile.ZipFile(patch.with_suffix(".zip")) as z:
        z.extractall(source)
    patch.with_suffix(".zip").unlink()
    git(source, "add", "-f", "--", "windows")
    tree = git(source, "write-tree")
    git(source, "diff", "--cached", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
        "--output=" + str(patch), "HEAD", "--")
    index = patch.with_suffix(".index")
    if index.exists():
        raise ValueError("Choose a clean report directory")
    try:
        env = {"GIT_INDEX_FILE": str(index)}
        git(source, "read-tree", "HEAD", env=env)
        git(source, "apply", "--cached", patch, env=env)
        if git(source, "write-tree", env=env) != tree:
            raise ValueError("Combined patch did not recreate the staged tree")
    finally:
        index.unlink(missing_ok=True)
    return tree


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--mirror", type=Path, help="Use an existing local clone with tags")
    args = parser.parse_args()
    baseline = json.loads((PORT / "ci/baseline.json").read_bytes())
    if not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", args.version) or not re.fullmatch("[0-9a-f]{40}", args.commit):
        parser.error("Expected a stable Sage version and full upstream commit")
    version = tuple(map(int, args.version.split(".")))
    base = tuple(map(int, baseline["version"].split(".")))
    if (version < base or version[0] != base[0] or version[1] - base[1] > baseline["max_minor_step"]
            or version == base and args.commit != baseline["commit"]):
        parser.error("Unreviewed release or rewritten upstream tag")
    port = git(PORT, "rev-parse", "HEAD")
    if os.environ.get("GITHUB_SHA", port) != port or git(PORT, "status", "--porcelain"):
        raise RuntimeError("Prepare from a clean port commit matching GITHUB_SHA")
    series = validate_series(PORT / "patches")
    root = args.root.resolve()
    source, reports = root / "sage", root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    patch = reports / f"SageMath-{args.version}-windows.patch"
    remote = str(args.mirror.resolve(strict=True)) if args.mirror else baseline["upstream"]
    fetch(source, remote, args.version, args.commit)
    tree = apply(source, series, patch)
    if source_info(source)["sage_version"] != args.version:
        raise ValueError("Patch changed the Sage release identity")
    inspect_source(source, reports)
    write_json(reports / "port.json", dict(version=args.version, upstream_commit=args.commit, port_commit=port,
                                         tree=tree, patch_sha256=sha256(patch), series=series))
    print(f"Verified combined patch for SageMath {args.version} at {tree}")


if __name__ == "__main__":
    main()
