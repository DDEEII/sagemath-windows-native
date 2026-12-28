"""Read Sage release identities without importing or executing the checkout.

Only the Sage version is dynamic. The archived bootstrap environment and
UCRT64 ABI are intentionally fixed and must be reviewed separately.
"""
import ast
from datetime import date
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
SITE = Path("lib/python3.14/site-packages")
STAGE_RECORD = "native-build.json"
RUNTIME_RECORD = "share/sage/windows-build.json"


def package_version(version):
    """Map Sage's dotted prerelease spelling to a PEP 440 local version."""
    match = re.fullmatch(r"([0-9]+\.[0-9]+(?:\.[0-9]+)?)(?:\.?(alpha|beta|a|b|rc|dev)([0-9]+))?", version)
    if not match:
        raise ValueError(f"Unsupported Sage version in VERSION.txt: {version!r}")
    release, stage, serial = match.groups()
    if stage:
        release += {"alpha": "a", "beta": "b", "dev": ".dev"}.get(stage, stage) + str(int(serial))
    return release + "+windows.ucrt64"


def source_info(source):
    """Require the two upstream version files to describe the same release."""
    root = Path(source)
    version = (root / "VERSION.txt").read_text(encoding="utf-8-sig").strip()
    dist_version = package_version(version)
    script = root / "src/sage/version.py"
    module = script.read_bytes()
    fields = {}
    for node in ast.parse(module, filename=str(script)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in {"version", "date", "banner"}:
                fields[key] = ast.literal_eval(node.value)
    if fields.get("version") != version:
        raise ValueError(f"VERSION.txt ({version}) disagrees with {script} ({fields.get('version')})")
    released = date.fromisoformat(fields.get("date", "")).isoformat()
    if fields.get("banner") != f"SageMath version {version}, Release Date: {released}":
        raise ValueError(f"Inconsistent Sage version banner in {script}")
    return {"sage_version": version, "sage_date": released, "distribution_version": dist_version,
            "version_py_sha256": hashlib.sha256(module).hexdigest()}


def default_runtime(source):
    source = Path(source).resolve()
    return source.parent / f"SageMath-{source_info(source)['sage_version']}-win64"


def component_args(parser):
    """Resolve the optional runtime only after parsing an explicit --source."""
    args = parser.parse_args()
    if args.runtime is None:
        source = getattr(args, "source", None) or getattr(args, "sage", None) or SOURCE
        args.runtime = default_runtime(source)
    return args


def write_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
