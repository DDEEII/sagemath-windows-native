"""Create and verify source previews or extension releases. No upload or network access."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

PORT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PORT))
from ci import overlay, release, test_runtime
from ci.overlay import load, require, sha


def git(repo, *args, index=None):
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.check_output(
        ["git", "-c", "core.symlinks=false", "-c", "core.autocrlf=false",
         "-c", "core.longpaths=true", *args],
        cwd=repo, env=env, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
    ).strip()


def export(repo, tree, destination, index, *, upstream=None, patch=None):
    """Export a pinned tree, including export-ignore files, without modifying the checkout."""
    git(repo, "read-tree", upstream or tree, index=index)
    if patch is not None:
        git(repo, "apply", "--cached", "--whitespace=nowarn", patch, index=index)
        require(git(repo, "write-tree", index=index) == tree, "Patch does not recreate staged Sage tree")
    destination.mkdir()
    git(repo, "checkout-index", "--all", "--prefix=" + destination.as_posix() + "/", index=index)


def regular(root, relative):
    path = root / relative
    require(path.is_file() and path.resolve() == path and path.is_relative_to(root),
            f"Missing or redirected input: {relative}")
    return path


def evidence(root, stage, with_extensions):
    """Only package named machine-readable reports. Exclude build logs and scratch files."""
    base = root / "reports"
    names = ["port.json", "extensions.json", "dependencies.json"]
    if with_extensions:
        names += ["installed.json", "resolved.json", "tests/summary.json"]
    records = {name: regular(base, name) for name in names}
    port = load(records["port.json"])
    version, commit, revision = port["version"], port["upstream_commit"], port["port_commit"]
    require(re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", version) and
            all(release.SHA.fullmatch(s) for s in (commit, revision, port["tree"])),
            "Invalid Sage version or Git identity")
    require(git(PORT, "rev-parse", "HEAD") == os.environ.get("GITHUB_SHA", revision) == revision,
            "Windows port commit differs from port.json")
    require(git(root / "sage", "rev-parse", "HEAD") == commit, "Unexpected upstream commit")
    require(git(root / "sage", "write-tree") == port["tree"], "Unexpected staged Sage tree")
    patch = f"SageMath-{version}-windows.patch"
    shutil.copyfile(regular(base, patch), stage / patch)
    require(sha(stage / patch) == port["patch_sha256"], "Sage patch SHA-256 mismatch")
    for name in names:
        if name in ("port.json", "tests/summary.json"):
            continue
        data = load(records[name])
        require(data.get("status") == "passed" and data.get("blockers") == [],
                f"Expected a passing report: {name}")
    require((base / "licenses.json").is_file(), "Missing license audit")
    records["licenses.json"] = regular(base, "licenses.json")
    licenses = load(records["licenses.json"])
    require(licenses["header_source_references"] == 22 and licenses["bundled_static_sources"] > 0
            and licenses["indexed_archives"] > 0, "Incomplete license inventory")
    if with_extensions:
        require(licenses["verified_cache_files"] == licenses["indexed_archives"]
                and licenses["verified_additional_header_files"] == 17,
                "Incomplete license audit for compiler inputs")
    if with_extensions:
        summary = load(records["tests/summary.json"])
        stages = summary["stages"]
        require(summary["version"] == version and summary["status"] == "passed"
                and summary["total"] == summary["passed"] == len(test_runtime.STAGES)
                and summary["failed"] == summary["pending"] == 0
                and tuple(s["name"] for s in stages) == test_runtime.STAGES
                and all(s["status"] == "passed" and s["exit_code"] == 0 for s in stages),
                "Incomplete runtime tests")
        records["full-build.json"] = regular(root, "work/full-build.json")
        build = load(records["full-build.json"])
        require(build["installed"] is True and build["success"] is True and build["failed"] == 0
                and build["total"] == build["built"] > 0
                and build["plan_sha256"] == sha(records["extensions.json"]),
                "Incomplete build or different extension plan")
    with zipfile.ZipFile(stage / "build-reports.zip", "x") as reports:
        for name, path in records.items():
            reports.writestr(zipfile.ZipInfo(name), path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(stage / "build-reports.zip") as reports:
        require(reports.testzip() is None and reports.namelist() == list(records), "Invalid reports ZIP")
    return {key: port[key] for key in ("version", "upstream_commit", "port_commit", "patch_sha256", "tree")}


def include_sources(work, source):
    """Include only the pinned development archives used by ci/devheaders.py."""
    specs = load(regular(source, "port/ci/headers/sources.json"))
    require(len(specs) == len({s["package"] for s in specs}) == 22, "Unexpected development source list")
    for item in specs:
        name = item["archive"]
        require(re.fullmatch(r"[A-Za-z0-9_+.-]+\.tar\.(?:gz|bz2|xz)", name), "Invalid source archive name")
        fallback = "fullcc/full-deps/cache/" + name
        relative = item.get("existing", fallback)
        require(re.fullmatch(r"(?:[A-Za-z0-9_+.-]+/)+" + re.escape(name), relative)
                and not {"..", "."}.intersection(relative.split("/")), "Invalid source cache path")
        old = work / relative
        if (not old.is_file() or old.resolve() != old or old.stat().st_size != item["bytes"]
                or sha(old) != item["sha256"]):
            relative = fallback
        src = regular(work, relative)
        dest = source / "work" / relative
        require(not dest.exists() and src.stat().st_size == item["bytes"], f"Invalid source size: {name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        require(sha(dest) == item["sha256"], f"Source hash mismatch: {name}")
    return len(specs)


def archive(exe, source, out):
    # Checkout-index writes Git symlinks as plain files, the same as a Windows
    # clone with core.symlinks=false. Do not follow filesystem redirects here.
    files = []
    for path in source.rglob("*"):
        require(not path.is_symlink() and not path.is_junction(), "Unexpected link in source staging area")
        if path.is_file():
            relative = path.relative_to(source).as_posix()
            require("\n" not in relative and "\r" not in relative and ".git" not in path.parts,
                    f"Invalid source name: {relative}")
            files.append(relative)
    index = source.parent / "source-files.txt"
    index.write_text("".join(f"{name}\n" for name in sorted(files)), encoding="utf-8", newline="\n")
    subprocess.run([exe, "a", "-t7z", "-mx=3", "-mmt=2", "-ms=32m", "-mtm=off", "-mta=off",
                    "-mtc=off", "-scsUTF-8", "-spd", "-bd", out, "@" + str(index)],
                   cwd=source, stdin=subprocess.DEVNULL, check=True)
    subprocess.run([exe, "t", "-t7z", "-bd", out], stdin=subprocess.DEVNULL, check=True)


def installer(source, stage, version, source_hash, extensions_hash):
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    require(re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repo),
            "Set GITHUB_REPOSITORY to the Windows port owner/repository")
    name = "Install-SageMath.ps1"
    text = regular(source, "port/" + name).read_text(encoding="utf-8-sig")
    for key, value in {"VERSION": version, "REPOSITORY": repo, "SOURCE_SHA256": source_hash,
                       "EXTENSIONS_SHA256": extensions_hash}.items():
        marker = "@" + key + "@"
        require(text.count(marker) == 1, f"Expected one {marker} in the installer")
        text = text.replace(marker, value)
    (stage / name).write_text(text, encoding="utf-8-sig", newline="\r\n")


def check_relocation(source, scratch, report):
    """Use the exported port, not the original checkout, to rebuild the input plan."""
    scratch.mkdir()
    plan = scratch / "extensions.json"
    ci = source / "port/ci"
    subprocess.run([sys.executable, "-B", ci / "extensions.py", "--source", source / "sage",
                    "--out", plan], cwd=scratch, check=True)
    subprocess.run([sys.executable, "-B", ci / "overlay.py", "verify-inputs", "--source", source / "sage",
                    "--plan", plan, "--work", scratch / "work", "--report", report], cwd=scratch, check=True)


def package(root, assets, with_extensions):
    require(not assets.exists() or (assets.is_dir() and not any(assets.iterdir())),
            "Choose a new or empty release directory")
    assets.parent.mkdir(parents=True, exist_ok=True)
    exe = overlay.archiver()
    with tempfile.TemporaryDirectory(prefix="pkg-", dir=assets.parent) as tmp:
        temp = Path(tmp)
        stage, source = temp / "assets", temp / "src"
        stage.mkdir()
        source.mkdir()
        meta = evidence(root, stage, with_extensions)
        version = meta["version"]
        prefix = f"SageMath-{version}"
        patch = stage / f"{prefix}-windows.patch"
        export(root / "sage", meta["tree"], source / "sage", temp / "sage-index",
               upstream=meta["upstream_commit"], patch=patch)
        export(PORT, meta["port_commit"], source / "port", temp / "port-index")
        require(regular(source, "sage/VERSION.txt").read_text(encoding="utf-8").strip() == version,
                "Incorrect VERSION.txt in the source package")
        for script in ("port/ci/build.py", "port/ci/requirements.txt"):
            regular(source, script)
        meta.update(schema_version=1, distribution="win64-extensions" if with_extensions else "windows-source")
        if with_extensions:
            meta["development_sources"] = include_sources(root / "work", source)
        sources = stage / f"{prefix}-windows-source.7z"
        archive(exe, source, sources)
        if with_extensions:
            compiled = stage / f"{prefix}-win64-extensions.7z"
            check_relocation(source, temp / "installation check", root / "work/full-build.json")
            overlay.pack(root / f"{prefix}-win64", root / "work/full-build.json", compiled, exe)
            installer(source, stage, version, sha(sources), sha(compiled))
        meta["artifacts"] = {p.name: {"sha256": sha(p), "bytes": p.stat().st_size}
                             for p in sorted(stage.iterdir())}
        (stage / "provenance.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n",
                                               encoding="utf-8", newline="\n")
        lines = [f"{sha(p)}  {p.name}\n" for p in sorted(stage.iterdir())]
        (stage / release.CHECKSUMS).write_text("".join(lines), encoding="ascii", newline="\n")
        release.main(["--check-only", "--overlay" if with_extensions else "--source-only",
                      "--version", version, "--commit", meta["upstream_commit"], "--assets", str(stage)])
        if assets.exists():
            assets.rmdir()  # fails if any other process populated the output directory
        stage.rename(assets)
    print(f"Verified {meta['distribution']} artifacts for SageMath {version} at {assets}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--overlay", action="store_true", help="Include tested Sage extensions and installer")
    args = parser.parse_args(argv)
    package(args.root.resolve(strict=True), args.assets.resolve(), args.overlay)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"Packaging stopped. {error}")
