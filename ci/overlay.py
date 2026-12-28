"""Pack or install only the Sage extensions produced by the full Windows build.

The release installer verifies the outer archive against its pinned digest.
For manual installs, verify SHA256SUMS.txt before using an archive.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci import extensions

SITE = Path("lib/python3.14/site-packages")
REPORT = "full-build.json"
NOTICES = ("LICENSE", "COPYING.txt", "THIRD_PARTY.md")
MARKER = "share/sage/windows-build.json"
SUFFIX = extensions.ABI["suffix"]
HASH = re.compile("[a-f0-9]{64}")
MODULE = re.compile(r"sage(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archiver(override=None):
    if override:
        return override.resolve(strict=True)
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return Path(found)
    if sys.platform == "win32":
        sys.path.insert(0, str(ROOT / "windows"))
        from prepare_runtime import find_archiver
        return find_archiver(None)
    raise FileNotFoundError("Install 7-Zip or specify --sevenzip PATH")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"Repeated JSON key {key!r} in {path.name}")
            result[key] = value
        return result
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def targets(modules):
    result = {}
    for item in modules:
        name = item["name"]
        require(MODULE.fullmatch(name) and name not in extensions.AUXILIARY, f"Invalid Sage module {name}")
        binary = name.replace(".", "/") + SUFFIX
        require(item.get("binary", binary) == binary, f"Unexpected ABI or filename for {name}")
        key = (SITE / binary).as_posix()
        require(key not in result, f"Duplicate Sage module {name}")
        result[key] = dict(item, binary=binary)
    require(result and len(result) == len({key.lower() for key in result}), "Empty or ambiguous module set")
    return result


def reviewed_targets(recipe):
    require(recipe.get("schema_version") == 1 and recipe.get("status") == "passed"
            and recipe.get("blockers") == [] and recipe.get("abi") == extensions.ABI,
            "Expected a passing Windows extension plan")
    expected = targets(recipe["modules"])
    for item in expected.values():
        require(re.fullmatch(r"src/sage/(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.pyx", item["source"]),
                "Invalid Cython source path")
        if item.get("overlay"):
            require(re.fullmatch(r"windows/[a-zA-Z0-9_]+\.pyx", item["overlay"]), "Invalid overlay path")
    for path in recipe["generated_files"]:
        require(re.fullmatch(r"src/sage/(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.(?:c|h|py|pxd|pyx)", path),
                f"Invalid generated file path: {path}")
    return expected


def check_payload(root, report, expected):
    """Validate names, ABI, compiler provenance and every installed byte."""
    data = load(report)
    rows = targets(data["modules"])
    require(set(rows) == set(expected), "Report differs from extension plan")
    require(data.get("installed") is True and HASH.fullmatch(data.get("plan_sha256", "")),
            "Expected an installed, full compiler report")
    for path, row in rows.items():
        require(row["output"] == path and row["source"] == expected[path]["source"],
                f"Source or output mismatch for {row['name']}")
        require(all(HASH.fullmatch(row.get(key, "")) for key in ("source_sha256", "generated_sha256", "sha256")),
                f"Missing compiler hashes for {path}")
        binary = root / path
        require(binary.is_file() and binary.resolve().is_relative_to(root)
                and binary.stat().st_size == row["bytes"], f"Missing or incorrect binary {path}")
    actual = {p.relative_to(root).as_posix() for p in (root / SITE / "sage").rglob("*.pyd")}
    require(actual == set(expected), "Missing or stale Sage extensions in payload")
    plan = {"modules": list(expected.values())}
    plan["runtime"], abi_errors = extensions.check_runtime(root, plan)
    _, build_errors = extensions.check_build(data, plan)
    errors = abi_errors + build_errors
    require(not errors, "\n".join(errors))
    return data


def members(exe, archive, allowed):
    """Only accept the exact regular files the packer writes, before extraction."""
    listing = subprocess.check_output([exe, "l", "-t7z", "-slt", "-ba", "-sccUTF-8", archive],
                                      stdin=subprocess.DEVNULL, text=True, encoding="utf-8", timeout=120)
    seen = set()
    for block in listing.strip().split("\n\n"):
        info = {}
        for line in block.splitlines():
            key, separator, value = line.partition(" = ")
            require(separator and key not in info, "Ambiguous archive listing")
            info[key] = value
        name = info["Path"].replace("\\", "/")
        require(name in allowed and name not in seen, f"Unexpected or duplicate archive entry: {name}")
        require(info.get("Encrypted") == "-" and info.get("Attributes") in ("A", "A -rw-r--r--")
                and not any(key in info for key in ("Symbolic Link", "Hard Link", "Alternate Stream")),
                f"Unexpected file attributes for {name}")
        require(0 < int(info["Size"]) <= 256 * 1024**2, f"Invalid member size for {name}")
        seen.add(name)
    require(seen == set(allowed), "Archive is missing required files")


def unpack(exe, archive, dest, allowed):
    members(exe, archive, allowed)
    dest.mkdir()
    subprocess.run([exe, "x", "-t7z", "-bd", "-y", "-o" + str(dest), archive],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
    actual = set()
    for path in dest.rglob("*"):
        require(not path.is_symlink() and not path.is_junction() and path.resolve().is_relative_to(dest),
                f"Unsafe extracted path {path}")
        if path.is_file():
            actual.add(path.relative_to(dest).as_posix())
    require(actual == set(allowed), "Extracted extension package has unexpected contents")
    for name in NOTICES:
        require(sha(dest / name) == sha(ROOT / name), f"Incorrect packaged notice: {name}")


def pack(runtime, report, out, exe):
    marker = load(runtime / MARKER)
    require(marker.get("scope") == "all-sage-extensions" and marker.get("report_sha256") == sha(report),
            "Runtime and completed compiler report do not match")
    expected = targets(load(report)["modules"])
    require(marker["sage_extensions"] == len(expected), "Wrong runtime module count")
    locked = load(extensions.LOCK)["modules"]
    require(set(locked) <= {m["name"] for m in expected.values()}, "Report omits required Sage targets")
    check_payload(runtime, report, expected)
    out.parent.mkdir(parents=True, exist_ok=True)
    require(not out.exists(), f"Choose a new archive name: {out}")
    with tempfile.TemporaryDirectory(prefix="overlay-", dir=out.parent) as temp:
        stage = Path(temp)
        source = stage / "payload"
        source.mkdir()
        files = {REPORT: report, **{key: ROOT / key for key in NOTICES},
                 **{key: runtime / key for key in expected}}
        for name, path in files.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        index = stage / "files.txt"
        index.write_text("".join(f"{name}\n" for name in sorted(files)), encoding="utf-8", newline="\n")
        archive = stage / "extensions.7z"
        subprocess.run([exe, "a", "-t7z", "-mx=5", "-mmt=2", "-ms=32m", "-mtm=off",
                        "-mta=off", "-mtc=off", "-scsUTF-8", "-bd", archive, "@" + str(index)],
                       check=True, cwd=source, stdin=subprocess.DEVNULL)
        verify = stage / "verify"
        unpack(exe, archive, verify, files)
        for name, path in files.items():
            require(sha(verify / name) == sha(path), f"Round-trip mismatch for {name}")
        archive.rename(out)
    print(f"Packed {len(expected)} Sage extensions into {out} (SHA256 {sha(out)})")


def prepare_inputs(source, runtime, plan, work, data):
    """Recreate all compiler-side patches and generated files as an installer would."""
    from ci.compile_all import Build
    require(data["plan_sha256"] == sha(plan), "Different Sage extension plan for this package")
    build = Build(argparse.Namespace(source=source, runtime=runtime, work=work, plan=plan,
                                     scratch=None, no_install=False))
    require({m["name"]: m["source"] for m in build.plan["modules"]} ==
            {m["name"]: m["source"] for m in data["modules"]},
            "Compiler sources differ from the installation plan")
    build.prepare()
    for row in data["modules"]:
        require(sha(build.base / row["source"]) == row["source_sha256"],
                f"Wrong Cython source for {row['name']}")
    return build


def install(source, runtime, archive, plan, work, exe):
    from ci.compile_all import RC_BOOTSTRAP
    sys.path.insert(0, str(ROOT / "windows"))
    from sage_version import source_info
    identity = source_info(source)
    marker = load(runtime / MARKER)
    require(marker.get("scope") == "incremental" and marker.get("source") == identity
            and sha(runtime / SITE / "sage/version.py") == identity["version_py_sha256"],
            "Run windows/install.py for the corresponding Sage source first")
    expected = reviewed_targets(load(plan))
    bootstrap = (SITE / ("sage/_bootstrap" + SUFFIX)).as_posix()
    present = {p.relative_to(runtime).as_posix() for p in (runtime / SITE / "sage").rglob("*.pyd")}
    require(present <= set(expected) | {bootstrap}, "Unexpected existing Sage extensions")
    if bootstrap in present:
        require(sha(runtime / bootstrap) == RC_BOOTSTRAP, "Refusing to remove an unknown Sage bootstrap")
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="overlay-", dir=work) as temp:
        stage = Path(temp) / "payload"
        unpack(exe, archive, stage, set(expected) | {REPORT, *NOTICES})
        data = check_payload(stage, stage / REPORT, expected)
        build = prepare_inputs(source, runtime, plan, work, data)
        for key, row in targets(data["modules"]).items():
            target = build.out / key
            require(target.resolve().is_relative_to(build.out.resolve())
                    and (runtime / key).resolve().is_relative_to(runtime), f"Invalid output path: {key}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(stage / key, target)
            require(sha(target) == row["sha256"], f"Corrupt staged extension: {key}")
        build.install(data["modules"])
        check_payload(runtime, stage / REPORT, expected)
        (stage / REPORT).replace(work / REPORT)
    subprocess.run([sys.executable, "-B", source / "windows/refresh_metadata.py",
                    "--source", source, "--runtime", runtime, "--report", work / REPORT], check=True)
    print(f"Verified and installed {len(expected)} Sage extensions in {runtime}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    review = actions.add_parser("verify-inputs", help="Check all compiler sources from a relocated release")
    for name in ("source", "plan", "work", "report"):
        review.add_argument("--" + name, type=lambda s: Path(s).resolve(), required=True)
    for action, names in (("pack", ("runtime", "report", "out")),
                          ("install", ("source", "runtime", "archive", "plan", "work"))):
        cmd = actions.add_parser(action)
        for name in names:
            cmd.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
        cmd.add_argument("--sevenzip", type=Path)
    args = vars(parser.parse_args(argv))
    action = args.pop("action")
    if action == "verify-inputs":
        data = load(args.pop("report"))
        prepare_inputs(**args, runtime=args["work"] / "runtime", data=data)
        print("Verified relocated input hashes for", len(data["modules"]), "Sage extensions")
        return
    fn = pack if action == "pack" else install
    exe = archiver(args.pop("sevenzip"))
    fn(**args, exe=exe)


if __name__ == "__main__":
    main()
