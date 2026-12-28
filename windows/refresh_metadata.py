"""Record the Sage source release and the scope of this local Windows build.

install.py calls write_metadata() for the initial incremental installation.
Run this utility after the full build, with its completed compiler report.
"""
import argparse
import base64
import csv
from email.parser import BytesHeaderParser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tomllib

import prepare_runtime as base
from sage_version import RUNTIME_RECORD, SITE, SOURCE, source_info, write_json

SUFFIX = ".cp314-mingw_x86_64_ucrt_gnu.pyd"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def distribution(site, identity):
    """Only replace the pinned base or a previous installation of this port."""
    current = list(site.glob("sagemath-*.dist-info"))
    target = site / f"sagemath-{identity['distribution_version']}.dist-info"
    if len(current) != 1:
        raise ValueError(f"Expected exactly one Sage distribution in {site}")
    info = current[0]
    headers = BytesHeaderParser().parsebytes((info / "METADATA").read_bytes())
    if (headers.get("Name", "").lower() != "sagemath"
            or headers.get("Version") not in {base.BASE_DIST_VERSION, identity["distribution_version"]}
            or info.name != f"sagemath-{headers['Version']}.dist-info"):
        raise ValueError(f"Unrelated Sage distribution at {info}. Prepare a fresh runtime.")
    return info, target


def project_metadata(source, identity):
    """Read current project metadata, including dependency changes since the RC."""
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if project["name"] != "sagemath" or project["license-files"] != ["COPYING.txt"]:
        raise ValueError("Review changed project name or license files before packaging")
    fields = [
        ("Metadata-Version", "2.4"), ("Name", project["name"]),
        ("Version", identity["distribution_version"]), ("Summary", project["description"]),
        ("License-Expression", project["license"]), ("License-File", "COPYING.txt"),
        ("Requires-Python", project["requires-python"]),
    ]
    for author in project.get("authors", []):
        if "email" in author:
            fields.append(("Author-Email", f"{author['name']} <{author['email']}>"))
        else:
            fields.append(("Author", author["name"]))
    windows = "Operating System :: Microsoft :: Windows"
    for classifier in dict.fromkeys([*project["classifiers"], windows]):
        fields.append(("Classifier", classifier))
    for key, value in project.get("urls", {}).items():
        fields.append(("Project-URL", f"{key}, {value}"))
    cloudpickle = 'cloudpickle>=3.1.3; sys_platform == "win32"'
    for dep in dict.fromkeys([*project["dependencies"], cloudpickle]):
        fields.append(("Requires-Dist", dep))
    for extra, deps in project.get("optional-dependencies", {}).items():
        extra = re.sub("[-_.]+", "-", extra.lower())
        fields.append(("Provides-Extra", extra))
        for dep in deps:
            requirement, _, marker = dep.partition(";")
            condition = f"({marker.strip()}) and " if marker.strip() else ""
            fields.append(("Requires-Dist", f'{requirement.strip()}; {condition}extra == "{extra}"'))
    readme = project["readme"]
    fields.append(("Description-Content-Type", readme["content-type"]))
    if any("\n" in value or "\r" in value for _, value in fields):
        raise ValueError("Unexpected newline in package metadata")
    body = (source / readme["file"]).read_text(encoding="utf-8")
    return "".join(f"{key}: {value}\n" for key, value in fields) + "\n" + body


def validate_report(rt, report):
    """Require a successful, one-to-one match with every installed Sage .pyd."""
    payload = report.read_bytes()
    result = json.loads(payload)
    modules = result.get("modules")
    if (result.get("schema_version") != 1 or result.get("success") is not True
            or not isinstance(modules, list) or not modules or result.get("failed") != 0
            or result.get("built") != len(modules) or result.get("total") != len(modules)):
        raise ValueError(f"Incomplete Sage extension build in {report}")
    root = (rt / SITE / "sage").resolve(strict=True)
    if not root.is_relative_to(rt):
        raise ValueError("Sage package is outside the runtime")
    hashes = {}
    for row in modules:
        name = row["name"]
        output = Path(row["output"])
        expected = SITE / (name.replace(".", "/") + SUFFIX)
        if (row.get("status") != "built" or not name.startswith("sage.")
                or not all(part.isidentifier() for part in name.split("."))
                or output.as_posix() != expected.as_posix() or output in hashes):
            raise ValueError(f"Invalid extension record for {name}")
        binary = (rt / output).resolve(strict=True)
        if not binary.is_relative_to(root) or sha(binary) != row["sha256"]:
            raise ValueError(f"Extension does not match the build report: {name}")
        hashes[output] = row["sha256"]
    actual = {p.relative_to(rt) for p in (rt / SITE / "sage").rglob("*.pyd")}
    if set(hashes) != actual:
        raise ValueError(f"Unaccounted Sage extensions: {sorted(str(p) for p in set(hashes) ^ actual)}")
    return hashes, hashlib.sha256(payload).hexdigest()


def write_metadata(rt, source, identity, report=None):
    site = rt / SITE
    current, info = distribution(site, identity)
    if sha(site / "sage/version.py") != identity["version_py_sha256"] or source_info(source) != identity:
        raise ValueError("Installed Sage version does not match the compilation source")
    marker = rt / RUNTIME_RECORD
    build = dict(schema_version=1, source=identity, official_release=False,
                 bootstrap=dict(archive=base.ASSET, url=base.URL, sha256=base.SHA256),
                 scope="incremental")
    if report is not None:
        if current != info or json.loads(marker.read_bytes()).get("source") != identity:
            raise ValueError("Install the matching Windows port before updating its metadata")
        hashes, digest = validate_report(rt, report)
        build.update(scope="all-sage-extensions", sage_extensions=len(hashes), report_sha256=digest)
    metadata = project_metadata(source, identity)
    if current != info:
        current.rename(info)
    (info / "METADATA").write_text(metadata, encoding="utf-8", newline="\n")
    (info / "licenses").mkdir(exist_ok=True)
    shutil.copyfile(source / "COPYING.txt", info / "licenses/COPYING.txt")
    (info / "direct_url.json").unlink(missing_ok=True)
    (info / "INSTALLER").write_text("sage-windows-port\n", encoding="ascii")
    (info / "entry_points.txt").write_text("[console_scripts]\nsage = sage.cli:main\n", encoding="ascii")
    write_json(marker, build)
    record = info / "RECORD"
    temporary = record.with_suffix(".tmp")
    files = [rt / "bin/sage.exe", rt / "sage.exe", rt / "sage.bat", marker]
    for directory in [site / "sage", info]:
        files.extend(p for p in directory.rglob("*") if p.is_file() and p not in (record, temporary)
                     and "__pycache__" not in p.parts and p.suffix != ".pyc")
    with temporary.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        for path in sorted(files):
            with path.open("rb") as inp:
                digest = hashlib.file_digest(inp, "sha256").digest()
            tag = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
            writer.writerow([Path(os.path.relpath(path, site)).as_posix(), "sha256="+tag, path.stat().st_size])
        writer.writerow([record.relative_to(site).as_posix(), "", ""])
    temporary.replace(record)
    print(f"Recorded {identity['distribution_version']} ({build['scope']}) in {marker}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True, help="Completed full-build.json")
    args = parser.parse_args()
    write_metadata(args.runtime.resolve(strict=True), args.source, source_info(args.source), args.report)


if __name__ == "__main__":
    main()
