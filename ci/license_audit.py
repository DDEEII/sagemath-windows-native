"""Verify attribution and source references offline. No binaries are executed.

The default audit uses only Python's standard library. The optional package
checks use zstandard on hosts without native Python zstd support.
"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
NOTICES = {
    "LICENSE", "COPYING.txt", "windows/PORT-LICENSE.txt",
    "licenses/GPL-2.0.txt", "licenses/Singular-COPYING.txt",
    "licenses/nauty-COPYRIGHT", "licenses/nauty-LICENSE-2.0.txt",
    "licenses/GAP-COPYRIGHT", "licenses/LGPL-2.1.txt", "licenses/FFLAS-FFPACK-AUTHORS",
    "licenses/LinBox-AUTHORS", "licenses/HiGHS-LICENSE.txt",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_json(path):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), f"{path} contains duplicate keys")
        return data
    return json.loads((ROOT / path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_file(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require(actual == expected, f"SHA-256 mismatch for {path}")


def zstd_members(stream, expected):
    """Read only named small metadata entries, without unpacking to disk."""
    try:
        from compression.zstd import ZstdFile
    except ImportError:
        from zstandard import ZstdDecompressor
        reader = ZstdDecompressor().stream_reader(stream)
    else:
        reader = ZstdFile(stream)
    found = {}
    with reader, tarfile.open(fileobj=reader, mode="r|") as archive:
        for item in archive:
            if item.name in expected:
                require(item.isfile() and item.size <= 2**22, f"Invalid metadata {item.name}")
                found[item.name] = archive.extractfile(item).read()
                if found.keys() == expected:
                    break
    require(found.keys() == expected, f"Missing metadata {expected - found.keys()}")
    return found


def check_msys(path, source, pkg):
    with path.open("rb") as stream:
        files = zstd_members(stream, {".BUILDINFO", ".PKGINFO"})
    build = files[".BUILDINFO"].decode().splitlines()
    info = files[".PKGINFO"].decode().splitlines()
    for key, value in (("pkgbase", source["pkgbase"]), ("pkgname", pkg["package"]),
                       ("pkgver", source["version"]), ("pkgbuild_sha256sum", source["pkgbuild_sha256"])):
        require(f"{key} = {value}" in build, f"Wrong {key} for {path}")
    licenses = [line[10:] for line in info if line.startswith("license = ")]
    require(licenses == pkg["licenses"], f"Wrong license list for {path}")
    if "homepage" in pkg:
        require("url = " + pkg["homepage"] in info, f"Wrong homepage for {path}")
    if "build" in pkg:
        require(f"packager = CI ({pkg['build']})" in build, f"Wrong CI origin for {path}")


def check_conda(path, pkg):
    expected = {"info/about.json"}
    if "source" in pkg:
        expected.add("info/recipe/meta.yaml")
        expected.update("info/recipe/" + p for p in pkg["patches"])
    with ZipFile(path) as archive:
        [name] = [n for n in archive.namelist() if n.startswith("info-") and n.endswith(".tar.zst")]
        with archive.open(name) as stream:
            files = zstd_members(stream, expected)
    info = json.loads(files["info/about.json"])
    recipe = info["extra"]["remote_url"] + "/tree/" + info["extra"]["sha"]
    require(pkg["license"] == info["license"] and pkg["recipe"] == recipe, f"Wrong origin for {path}")
    if "source" in pkg:
        text = files["info/recipe/meta.yaml"].decode().replace("http://", "https://")
        for field in ("sha256", "url"):
            require(pkg["source"][field] in text, f"Wrong source {field} for {path}")
        listed = re.findall(r"^\s*- (patches/\S+)", text, re.MULTILINE)
        require(set(listed) == pkg["patches"].keys(), f"Wrong patch list for {path}")
        for patch, sha in pkg["patches"].items():
            require(digest(files["info/recipe/" + patch]) == sha, f"Wrong patch {patch} for {path}")


def audit(work=None, sources=None, partial=False, headers=None):
    data = read_json("licenses/source-inputs.json")
    cache = read_json("windows/windows-cache.json")
    baseline = read_json("ci/baseline.json")
    require(data["schema"] == 1 and data["baseline"] == baseline["commit"], "Wrong source baseline")
    require(data["singular"] == cache["singular"], "Wrong Singular revision")
    attribution = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    require(NOTICES <= data["notices"].keys(), "Missing license records")
    for name, sha in data["notices"].items():
        raw = (ROOT / name).read_bytes().replace(b"\r\n", b"\n").strip()
        require(digest(raw) == sha and name in attribution, f"Check notice and attribution for {name}")
    for commit in (data["baseline"], data["singular"]["commit"], data["runtime"]["native.7z"]["reference"].split("/")[-1]):
        require(commit in attribution, f"Missing upstream reference {commit}")

    series = read_json("patches/series.json")
    patches = sorted(p.name for p in (ROOT / "patches").glob("*.patch"))
    require(patches and sorted(p["file"] for p in series) == patches, "Incorrect patch list")
    for patch in series:
        raw = (ROOT / "patches" / patch["file"]).read_bytes()
        require(digest(raw) == patch["sha256"] and
                sum(line.startswith(b"diff --git ") for line in raw.splitlines()) == patch["files"],
                f"Check patch {patch['file']}")

    expected = {item["path"]: item for item in cache["archives"]}
    lock = read_json("ci/dependencies-lock.json")["inventory"]["archives"]
    require(len(cache["archives"]) == len(expected) and lock.keys() == expected.keys(), "Incorrect archive list")
    index = {}
    extra = {}

    def archive(key, sha):
        path = PurePosixPath(key)
        require(key in expected and key not in index and not path.is_absolute()
                and ".." not in path.parts and not set("\\:") & set(key), f"Invalid input {key}")
        require(re.fullmatch("[0-9a-f]{64}", sha) and sha == expected[key]["sha256"] == lock[key]["sha256"]
                and lock[key]["stage"] == expected[key]["stage"], f"Input mismatch for {key}")
        index[key] = sha
        if work:
            check_file(work / key, sha)

    def add_source(row):
        name = row["name"]
        require(row["url"].startswith("https://") and row["url"].endswith("/" + name)
                and re.fullmatch(r"[a-zA-Z0-9_.+~-]+", name)
                and re.fullmatch("[0-9a-f]{64}", row["sha256"]), f"Invalid source {name}")
        extra[name] = row

    for key, sha in data["source_archives"].items():
        archive(key, sha)
    for key, row in data["runtime"].items():
        archive(key, row["sha256"])
        require(row["status"] and expected[key]["url"].startswith(row["release"].replace("/tag/", "/download/") + "/"),
                f"Wrong bootstrap release for {key}")
    for key, row in data["conda"].items():
        archive(key, row["sha256"])
        require(row["license"] and re.fullmatch(r"https://github.com/conda-forge/[\w-]+/tree/[0-9a-f]{40}",
                                                row["recipe"]), f"Wrong conda attribution for {key}")
        if "source" in row:
            add_source(row["source"])
        else:
            require(row["status"], f"Missing review status for {key}")
        if work:
            check_conda(work / key, row)
    for key, row in data["wheels"].items():
        archive(key, row["sha256"])
        require(row["license"] and row["name"] == lock[key]["distribution"] and
                row["version"] == lock[key]["version"], f"Wrong wheel for {key}")
        add_source(row["sdist"])
        if work:
            with ZipFile(work / key) as wheel:
                dlls = [n for n in wheel.namelist() if n.lower().endswith(".dll")]
                require(dlls == row["bundled_dlls"], f"Wrong wheel DLLs for {key}")
    for name, row in data["msys2"].items():
        require(name == f"{row['pkgbase']}-{row['version']}.src.tar.zst"
                and re.fullmatch(r"[a-zA-Z0-9_.+~-]+", name)
                and row["url"] == "https://repo.msys2.org/mingw/sources/" + name
                and re.fullmatch("[0-9a-f]{64}", row["pkgbuild_sha256"]) and row["packages"],
                f"Wrong MSYS2 source reference {name}")
        extra[name] = row
        for key, pkg in row["packages"].items():
            archive(key, pkg["sha256"])
            require(pkg["licenses"], f"Missing license field for {key}")
            if work:
                check_msys(work / key, row, pkg)
    require(index.keys() == expected.keys(), f"Missing archives {sorted(expected.keys() - index.keys())}")

    modules = read_json("ci/extensions-lock.json")["modules"]
    require({s["module"] for s in data["static_sources"].values()} ==
            {"sage.libs.coxeter3.coxeter", "sage.libs.sirocco"}, "Check static source set")
    for name, row in data["static_sources"].items():
        require(row["module"] in modules and name in attribution, f"Missing static dependency {name}")
        path = ROOT / "licenses/static-sources" / name
        if name in data["msys2"]:
            msys = data["msys2"][name]
            require(row["cache"] in msys["packages"] and row["sha256"] == msys["sha256"],
                    f"Unmatched MSYS2 source {name}")
            if work:
                recipe = msys["pkgbase"] + "/PKGBUILD"
                with path.open("rb") as stream:
                    files = zstd_members(stream, {recipe, row["upstream"]})
                require(digest(files[recipe]) == msys["pkgbuild_sha256"]
                        and digest(files[row["upstream"]]) == row["upstream_sha256"]
                        and row["upstream_sha256"].encode() in files[recipe], f"Wrong static source {name}")
        else:
            require(data["source_archives"][row["cache"]] == row["sha256"], f"Wrong source {name}")
        check_file(path, row["sha256"])

    header_sources = read_json("ci/headers/sources.json")
    checked_headers = 0
    for row in header_sources:
        if "existing" in row:
            require(index[row["existing"]] == row["sha256"], f"Wrong header source {row['package']}")
        elif headers:
            check_file(headers / row["archive"], row["sha256"])
            checked_headers += 1

    checked = 0
    if sources:
        for name, row in extra.items():
            path = sources / name
            if partial and not path.exists():
                continue
            if "sha256" in row:
                check_file(path, row["sha256"])
            if "pkgbuild_sha256" in row:
                recipe = row["pkgbase"] + "/PKGBUILD"
                with path.open("rb") as stream:
                    files = zstd_members(stream, {recipe})
                require(digest(files[recipe]) == row["pkgbuild_sha256"], f"Wrong recipe in {name}")
            checked += 1
        require(checked, "No recognized source archives")
    return {
        "baseline": data["baseline"], "notices": len(data["notices"]), "patches": len(series),
        "indexed_archives": len(index), "verified_cache_files": len(index) if work else 0,
        "msys2_recipes": len(data["msys2"]), "external_source_references": len(extra),
        "verified_external_files": checked, "bundled_static_sources": len(data["static_sources"]),
        "header_source_references": len(header_sources), "verified_additional_header_files": checked_headers,
        "scope": "Input metadata and file integrity only. Binary redistribution remains unverified.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, help="Check all locked cache files and embedded package metadata")
    parser.add_argument("--sources", type=Path, help="Directory holding MSYS2 sources, wheel sdists and PARI")
    parser.add_argument("--partial", action="store_true", help="Allow a subset of external source files")
    parser.add_argument("--headers", type=Path, help="Directory holding the additional source archives for headers")
    args = parser.parse_args()
    if args.partial and not args.sources:
        parser.error("--partial requires --sources")
    print(json.dumps(audit(args.work, args.sources, args.partial, args.headers), indent=2))
