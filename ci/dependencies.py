#!/usr/bin/env python3
"""Offline Windows dependency review for a patched Sage checkout (Python 3.11+).

Exit 0 allows the build to proceed. It does not certify runtime availability.
Exit 1 requires dependency review. Exit 2 means invalid input or baseline.
Only --freeze writes the baseline. Pass --runtime to measure a built tree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tomllib
from collections import Counter, defaultdict
from importlib.metadata import distributions
from pathlib import Path

try:
    from packaging.markers import Marker
    from packaging.requirements import Requirement
    from packaging.specifiers import InvalidSpecifier, SpecifierSet
    from packaging.utils import canonicalize_name as norm, parse_wheel_filename
    from packaging.version import InvalidVersion, Version
except ImportError:
    from pip._vendor.packaging.markers import Marker
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.specifiers import InvalidSpecifier, SpecifierSet
    from pip._vendor.packaging.utils import canonicalize_name as norm, parse_wheel_filename
    from pip._vendor.packaging.version import InvalidVersion, Version

HERE = Path(__file__).resolve().parent
SCHEMA = 1
UCRT = "mingw-w64-ucrt-x86_64-"
ALIASES = {
    "pkg-config": "pkgconf", "compiler/c": "gcc", "compiler/cpp": "gcc",
    "compiler/fortran": "gcc-fortran", "interface/blas": "openblas",
    "gmpxx": "gmp", "libgap": "gap", "libplanarity": "planarity",
    "gdlib": "libgd", "gd": "libgd", "libcliquer": "cliquer",
}


def read(path):
    return path.read_text(encoding="utf-8-sig")


def load(path):
    return json.loads(read(path))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(value, file, sort_keys=True, ensure_ascii=False, indent=2)
        file.write("\n")


def unique(table, key, value):
    suffix = 1
    base = key
    while key in table:
        if value == table[key]:
            return
        suffix += 1
        key = f"{base}#{suffix}"
    table[key] = value


def target_environment(version):
    minor = ".".join(version.split(".")[:2])
    return dict(
        python_version=minor, python_full_version=version,
        implementation_name="cpython", implementation_version=version,
        platform_python_implementation="CPython", sys_platform="win32",
        os_name="nt", platform_machine="AMD64", platform_system="Windows",
        platform_release="", platform_version="", extra="",
    )


def wheel_compatible(tag, version):
    major, minor = Version(version).release[:2]
    match = re.fullmatch(r"(cp|py)(\d)(\d*)", tag.interpreter)
    if not match or int(match[2]) != major or tag.platform not in ("win_amd64", "any"):
        return False
    if match[1] == "py":
        return tag.abi == "none" and (not match[3] or int(match[3]) <= minor)
    if not match[3]:
        return False
    if tag.abi == "abi3":
        return 2 <= int(match[3]) <= minor
    return int(match[3]) == minor and tag.abi in ("none", tag.interpreter)


def windows_locks(directory, blockers):
    """Keep build pins separate from runtime observations and source recipes."""
    packages, archives, auxiliary = {}, {}, {}
    cache = directory / "windows-cache.json"
    data = load(cache) if cache.exists() else {"archives": []}
    hashes = {}

    def check(name, sha, *, cached=False):
        if not re.fullmatch("[0-9a-f]{64}", sha):
            blockers.append(f"{name}: invalid SHA-256")
        if name in hashes and hashes[name] != sha:
            blockers.append(f"{name}: conflicting SHA-256 in Windows locks")
        if cached and cache.exists() and name not in hashes:
            blockers.append(f"{name}: missing archive in windows-cache.json")
        hashes[name] = sha

    for item in data["archives"]:
        path, sha = item["path"], item["sha256"]
        name = Path(path).name
        if path in archives:
            raise ValueError(f"duplicate Windows archive {path}")
        check(name, sha)
        archives[path] = {"stage": item["stage"], "sha256": sha}
        if name.startswith("mingw-w64-") and not name.startswith(UCRT):
            blockers.append(f"{path}: expected Windows UCRT x86_64 package")
    if "singular" in data:
        auxiliary["singular"] = {k: data["singular"][k] for k in ("commit", "tag")}
        if not re.fullmatch("[0-9a-f]{40}", auxiliary["singular"]["commit"]):
            blockers.append("singular: expected full pinned Git commit")
    for item in load(directory / "ucrt64.lock.json")["packages"]:
        name, pin, filename = item["name"], item["version"], item["filename"]
        if name in packages:
            raise ValueError(f"duplicate UCRT package {name}")
        check(filename, item["sha256"], cached=True)
        if filename != f"{UCRT}{name}-{pin}-any.pkg.tar.zst":
            blockers.append(f"{filename}: expected UCRT x86_64 {name} {pin}")
        packages[name] = dict(version=pin, sha256=item["sha256"],
                              depends=sorted(item.get("depends", [])))
    version = re.sub(r"-\d+$", "", packages["python"]["version"])
    target = target_environment(version)
    for path, item in archives.items():
        name = Path(path).name
        if name.endswith(".whl"):
            dist, ver, _, tags = parse_wheel_filename(name)
            item.update(distribution=dist, version=str(ver), tags=sorted(map(str, tags)))
            if not any(wheel_compatible(tag, version) for tag in tags):
                blockers.append(f"{name}: no compatible wheel for CPython {version} win_amd64")
    manifest = directory / "manifest.json"
    if manifest.exists():
        for item in load(manifest):
            name, filename = item["package"], item["file"]
            check(filename, item["sha256"], cached=True)
            if not filename.startswith(UCRT + name + "-"):
                blockers.append(f"{filename}: expected UCRT x86_64 {name}")
            auxiliary[f"notebook/{name}"] = dict(file=filename, sha256=item["sha256"])
    cvxpy = directory / "cvxpy_sources.json"
    if cvxpy.exists():
        for name, (_, sha) in load(cvxpy).items():
            check(name, sha, cached=True)
            auxiliary[f"cvxpy/{name}"] = sha
    return dict(target=target, ucrt=packages, archives=archives, auxiliary=auxiliary)


def fingerprint(locks):
    encoded = json.dumps(locks, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def observe_runtime(runtime, target):
    """Read metadata only. Never import or execute the inspected installation."""
    lib = runtime / "lib"
    site = lib / ("python" + target["python_version"]) / "site-packages"
    python = defaultdict(set)
    for dist in distributions(path=[str(site)]):
        if dist.name and dist.version:
            python[norm(dist.name)].add(dist.version)
    if not python:
        raise ValueError(f"no installed METADATA in {site}")
    # Upgraded installations can retain stale .dist-info directories. Only
    # disambiguate when the installed module contains a literal version.
    selected = {}
    for name, candidates in python.items():
        if len(candidates) > 1:
            init = site / name.replace("-", "_") / "__init__.py"
            if init.is_file():
                match = re.search(r"""(?m)^__version__[ \t]*=[ \t]*['"]([^'"]+)['"][ \t]*$""", read(init))
                if match and match[1] in candidates:
                    selected[name] = match[1]
    native = {}
    for pc in sorted((lib / "pkgconfig").glob("*.pc")):
        version = re.search(r"(?m)^Version:[ \t]*(\S+)", read(pc))
        if version and "$" not in version[1]:
            native[norm(pc.stem)] = [version[1]]
    return dict(python={k: sorted(v) for k, v in python.items()}, native=native,
                module_versions=selected)


def providers(locks, observations):
    libs = {"native": {}, "python": {}}
    for name, pin in locks["ucrt"].items():
        version = re.sub(r"-\d+$", "", pin["version"])
        if name.startswith("python-") or name == "cython":
            libs["python"][norm(name.removeprefix("python-"))] = [version]
        else:
            libs["native"][norm(name)] = [version]
    for kind in libs:
        libs[kind].update(observations.get(kind, {}))
    for name, version in observations.get("module_versions", {}).items():
        libs["python"][name] = [version]
    for alias, real in ALIASES.items():
        if alias in libs["native"]:
            libs["native"].setdefault(real, libs["native"][alias])
        elif real in libs["native"]:
            libs["native"][alias] = libs["native"][real]
    if "numpy" in libs["python"]:
        libs["native"]["numpy"] = libs["python"]["numpy"]
    return libs


def python_requirement(table, origin, raw, target, required):
    req = Requirement(raw)
    marker = raw.partition(";")[2].strip() if req.marker else ""
    record = dict(names=[norm(req.name)], kind="python", required=required,
                  active=not req.marker or req.marker.evaluate(environment=target),
                  constraint=",".join(sorted(map(str, req.specifier))))
    if marker:
        record["marker"] = marker
    if req.url or req.extras:
        record.update(url=req.url, extras=sorted(req.extras))
    unique(table, f"{origin}/{norm(req.name)}", record)


def recipe_text(source, package, name, default=""):
    """Read SPKG metadata with or without Git's core.symlinks support."""
    recipes = source / "build/pkgs"
    path = package / name
    seen = set()
    while True:
        if path in seen:
            raise ValueError(f"cyclic SPKG reference at {path}")
        if path.parent.resolve() != path.parent:
            raise ValueError(f"redirected SPKG directory at {path.parent}")
        if path.is_symlink():
            ref = path.readlink().as_posix()
        else:
            if not seen and not path.exists():
                return default
            text = read(path)
            ref = text.strip()
            if not re.match(r"^(?:\.{1,2}[/\\]|[/\\]|[a-zA-Z]:)", ref):
                return text
        seen.add(path)
        # Git writes link targets as plain files on many Windows checkouts.
        # Allow only the two shapes used upstream, even outside a Git worktree.
        sibling = re.fullmatch(r"\.\./([a-zA-Z0-9_][a-zA-Z0-9_.+-]*)/([^/]+)", ref)
        if path.parent != source and sibling and sibling[2] == name:
            path = recipes / sibling[1] / name
        elif path.parent != source and name == "package-version.txt" and ref == "../../../VERSION.txt":
            path = source / "VERSION.txt"
        else:
            raise ValueError(f"invalid SPKG reference at {path}: {ref!r}")


def spkgs(source, target, requirements):
    source = source.resolve()
    packages = {}
    for path in sorted((source / "build/pkgs").iterdir()):
        if not path.is_dir():
            continue

        def metadata(name, default=""):
            return recipe_text(source, path, name, default).strip()

        kind = metadata("type", "unclassified")
        version = metadata("package-version.txt")
        first = recipe_text(source, path, "dependencies").partition("\n")[0].partition("#")[0]
        normal, _, order = first.partition("|")
        row = dict(type=kind, version=version, depends=sorted(set(normal.split())),
                   order_only=sorted(set(order.split())))
        checksum = re.search(r"(?m)^sha256\s*=\s*(\S+)", metadata("checksums.ini"))
        if checksum:
            row["sha256"] = checksum[1]
        for filename in ("version_requirements.txt", "requirements.txt"):
            for line in metadata(filename).splitlines():
                raw = re.split(r"\s+#", line.strip())[0].strip()
                if not raw or raw.startswith("#"):
                    continue
                if raw.startswith("-"):
                    row.setdefault("directives", []).append(raw)
                    continue
                origin = f"build/pkgs/{path.name}/{filename}"
                required = kind in ("standard", "base")
                try:
                    python_requirement(requirements, origin, raw, target, required)
                except ValueError:
                    # Some Sage pins are Git revisions, e.g. pandoc_attributes >=8bc82f6d.
                    unique(requirements, origin + "/opaque",
                           dict(names=[norm(path.name)], kind="python", required=required,
                                active=True, constraint=raw, opaque=True))
        packages[path.name] = row
    if not packages:
        raise ValueError("no SPKG recipes in build/pkgs")
    return packages


def pyprojects(source, target, table, settings):
    for file in [source / "pyproject.toml", *sorted(source.glob("pkgs/*/pyproject.toml"))]:
        origin = file.relative_to(source).as_posix()
        main = file.parent == source
        data = tomllib.loads(read(file))
        project, build = data.get("project", {}), data.get("build-system", {})
        if main and not project:
            raise ValueError("pyproject.toml has no [project]")
        if "build-backend" in build:
            settings[f"{origin}/backend"] = build["build-backend"]
        if "requires-python" in project:
            table[f"{origin}/requires-python"] = dict(
                names=["python"], kind="native", required=main, active=True,
                constraint=",".join(sorted(map(str, SpecifierSet(project["requires-python"])))))
        groups = {"dependencies": project.get("dependencies", []),
                  "build-system": build.get("requires", [])}
        groups.update({f"extra/{k}": v for k, v in project.get("optional-dependencies", {}).items()})
        groups.update({f"group/{k}": v for k, v in data.get("dependency-groups", {}).items()})
        for key, entries in groups.items():
            for raw in entries:
                if isinstance(raw, dict) and "include-group" in raw:
                    settings[f"{origin}/{key}/include/{raw['include-group']}"] = True
                    continue
                python_requirement(table, f"{origin}/{key}", raw, target, main and "/" not in key)
        for group, value in data.get("external", {}).items():
            sections = value if isinstance(value, dict) else {"": value}
            for extra, entries in sections.items():
                for raw in entries:
                    identifier, _, marker = raw.partition(";")
                    match = re.fullmatch(r"(pkg:[^/]+/|virtual:)([\w.+/-]+)(.*)", identifier.strip())
                    if not match:
                        raise ValueError(f"{origin}: unsupported external requirement {raw!r}")
                    prefix, name, spec = match.groups()
                    constraint = spec.strip().strip("()")
                    if constraint.startswith("@"):
                        constraint = "==" + constraint[1:]
                    active = not marker or Marker(marker.strip()).evaluate(environment=target)
                    row = dict(names=[norm(name)], kind="native", active=active,
                               required=main and not group.startswith("optional-"),
                               constraint=constraint, declaration=raw)
                    section = group + ("/" + extra if extra else "")
                    unique(table, f"{origin}/external/{section}/{prefix}{name}", row)


# This lexer treats literal strings (including embedded Python/C) as opaque.
# Unknown conditions stay visible. Do not run Meson or code from the checkout.
TOKEN = re.compile(
    r"'''[\s\S]*?'''|'(?:\\.|[^'\\\n])*'|#[^\n]*|\\\n|\n|[ \t]+|"
    r"\w+|\+=|==|!=|.", re.ASCII)
CALLS = {"dependency", "find_library", "find_program", "find_installation",
         "subproject", "project", "option"}


def statements(path):
    current, stack = [], []
    for token in TOKEN.findall(read(path)):
        if token.startswith("#") or token == "\\\n":
            continue
        if token.isspace():
            if token == "\n" and current and not stack:
                yield current
                current = []
            continue
        if token == "'":
            raise ValueError(f"{path}: unclosed Meson string")
        if token in ("(", "[", "{"):
            stack.append({"(": ")", "[": "]", "{": "}"}[token])
        elif token in (")", "]", "}"):
            if not stack or stack.pop() != token:
                raise ValueError(f"{path}: mismatched Meson delimiters")
        current.append(token)
    if stack:
        raise ValueError(f"{path}: unclosed Meson call")
    if current:
        yield current


def arguments(tokens):
    depth, arg = 0, []
    for token in tokens:
        if token in ("(", "[", "{"):
            depth += 1
        if token in (")", "]", "}"):
            depth -= 1
            if depth < 0:
                break
        if depth == 0 and token == ",":
            if arg:
                yield arg
            arg = []
        else:
            arg.append(token)
    if arg:
        yield arg


def literals(tokens, variables):
    if len(tokens) == 1:
        item = tokens[0]
        return [item[1:-1]] if item.startswith("'") else variables.get(item)
    if tokens and tokens[0] == "[" and tokens[-1] == "]":
        parts = list(arguments(tokens[1:-1]))
        if all(len(p) == 1 and p[0].startswith("'") for p in parts):
            return [p[0][1:-1] for p in parts]
    return None


def condition(expr):
    simple = {"true": True, "false": False, "is_windows": True, "not is_windows": False}
    if expr in simple:
        return simple[expr]
    match = re.fullmatch(r"host_machine \. (system|cpu_family) \( \) (==|!=) '([^']+)'", expr)
    if match:
        result = match[3] == ("windows" if match[1] == "system" else "x86_64")
        return result if match[2] == "==" else not result
    return None


def meson(source, table, settings):
    options = {}
    paths = [p for p in (source / "meson.options", source / "meson_options.txt") if p.exists()]
    paths.extend([source / "meson.build", *sorted((source / "src").rglob("meson.build"))])
    for file in paths:
        origin = file.relative_to(source).as_posix()
        variables, conditions = {}, []
        for tokens in statements(file):
            if tokens[0] in ("if", "elif"):
                expr = condition(" ".join(tokens[1:]))
                if tokens[0] == "elif":
                    prev = conditions.pop()
                    expr = False if prev is True else expr
                conditions.append(expr)
                continue
            if tokens[0] == "else":
                prev = conditions.pop()
                conditions.append(None if prev is None else not prev)
                continue
            if tokens[0] == "endif":
                conditions.pop()
                continue
            active = False not in conditions
            if active and len(tokens) > 2 and tokens[1] in ("=", "+="):
                values = literals(tokens[2:], variables)
                if values is None:
                    variables.pop(tokens[0], None)
                else:
                    old = variables.get(tokens[0], []) if tokens[1] == "+=" else []
                    variables[tokens[0]] = old + values
            for i, method in enumerate(tokens[:-1]):
                if method not in CALLS or tokens[i + 1] != "(":
                    continue
                pos, kw = [], {}
                for arg in arguments(tokens[i + 2:]):
                    if len(arg) >= 2 and arg[1] == ":":
                        kw[arg[0]] = arg[2:]
                    else:
                        pos.append(arg)
                if method == "option":
                    name = pos[0][0].strip("'")
                    options[name] = "".join(kw.get("value", [])).strip("'")
                    continue
                if method == "project":
                    settings[origin + "/languages"] = [" ".join(t) for t in pos[1:]]
                    defaults = literals(kw.get("default_options", []), variables) or []
                    settings[origin + "/standards"] = sorted(
                        s for s in defaults if s.startswith(("c_std=", "cpp_std=")))
                    if "meson_version" not in kw:
                        continue
                    kw["version"] = kw["meson_version"]
                    pos = [["'meson'"]]
                if method == "find_installation":
                    if "modules" not in kw:
                        continue
                    pos = [kw["modules"]]
                if not pos:
                    continue  # py.dependency() references the selected interpreter.
                requirement = " ".join(kw.get("required", ["true"]))
                required = condition(requirement)
                feature = re.fullmatch(r"get_option \( '([^']+)' \)", requirement)
                enabled = active
                if feature and feature[1] in options:
                    state = options[feature[1]]
                    required = state in ("enabled", "true")
                    enabled = active and state not in ("disabled", "false")
                version = kw.get("version", [])
                specs = literals(version, variables)
                constraint = ",".join(specs) if specs else " ".join(version)
                names = []
                for expr in pos:
                    names.extend(literals(expr, variables) or ["$(" + " ".join(expr) + ")"])
                groups = [[n] for n in names] if method == "find_installation" else [names]
                for choices in groups:
                    kind = "python" if method in ("find_installation", "project") else "native"
                    row = dict(names=list(dict.fromkeys(norm(n) for n in choices)),
                               kind=kind, active=enabled, constraint=constraint,
                               required=required is not False, condition=requirement)
                    if method != "find_installation":
                        for k in ("modules", "has_headers", "static", "method", "fallback"):
                            if k in kw:
                                row[k] = " ".join(kw[k])
                    unique(table, f"{origin}/{method}/{row['names'][0]}", row)
        if conditions:
            raise ValueError(f"{origin}: unclosed Meson condition")


def source_requirement(source, key, req):
    """Verify only the matching release tools' own SPKG version constraints.

    These packages ship in the Sage source tree. This evidence is scoped to
    the exact SPKG self-reference. It cannot satisfy a runtime dependency.
    """
    match = re.fullmatch(r"build/pkgs/(sage_docbuild|sage_setup)/version_requirements\.txt/([^/]+)", key)
    if not match or norm(match[1]) != match[2] or not req["active"]:
        return None
    package, name = match.groups()
    if (req["names"] != [name] or set(req) != {"names", "kind", "active", "required", "constraint"}
            or req["kind"] != "python"
            or not re.fullmatch(r"~=[0-9]+(?:\.[0-9]+)+(?:(?:[ab]|rc)[0-9]+)?", req["constraint"])):
        return None
    recipe = source / "build/pkgs" / package / "package-version.txt"
    project = source / "pkgs" / name
    ref = recipe.readlink().as_posix() if recipe.is_symlink() else read(recipe).strip()
    version = read(source / "VERSION.txt").strip()
    metadata = tomllib.loads(read(project / "pyproject.toml"))
    dynamic = metadata.get("tool", {}).get("setuptools", {}).get("dynamic", {})
    if (ref != "../../../VERSION.txt" or read(project / "VERSION.txt").strip() != version
            or metadata.get("project", {}).get("name") != name
            or "version" not in metadata["project"].get("dynamic", [])
            or dynamic.get("version") != {"file": ["VERSION.txt"]}
            or not (source / "src" / package / "__init__.py").is_file()):
        return dict(state="conflict", reason=f"{name} does not match the Sage source release")
    if not SpecifierSet(req["constraint"]).contains(Version(version), prereleases=True):
        return dict(state="conflict", reason=f"Sage source {version} does not satisfy {req['constraint']}")
    return dict(state="source_compatible", provider=project.relative_to(source).as_posix(), versions=[version])


def resolve(req, versions):
    if not req["active"]:
        return {"state": "inactive"}
    if req.get("opaque"):
        return dict(state="unverified", reason="non-PEP 508 requirement " + req["constraint"])
    if req.get("url") or req.get("extras"):
        return dict(state="unverified", reason="URL or extra requires separate validation")
    candidates = {}
    for name in req["names"]:
        entries = versions[req["kind"]].get(name)
        if not entries:
            continue
        candidates[name] = entries
        try:
            constraint = SpecifierSet(req["constraint"])
            if not constraint or all(constraint.contains(Version(v)) for v in entries):
                return dict(state="compatible", provider=name, versions=entries)
        except (InvalidSpecifier, InvalidVersion):
            return dict(state="unverified", reason=f"cannot evaluate {req['constraint']} for {entries}")
    if not candidates:
        return dict(state="unverified", reason="no Windows version evidence for " + "|".join(req["names"]))
    return dict(state="conflict", reason=f"{candidates} do not all satisfy {req['constraint']}")


def major_changed(before, after):
    # SPKG upstream snapshots may use release dates or a Git commit as version.
    def major(value):
        match = re.match(r"^(\d{1,3})\.", value)
        return int(match[1]) if match else None
    a, b = major(before), major(after)
    return a is not None and b is not None and a != b


def compare(old, inventory, versions, report):
    """Review deltas against the last manually frozen inventory."""
    blockers, warnings, changes = report["blockers"], report["warnings"], report["changes"]
    for category in inventory:
        current, baseline = inventory[category], old.get(category, {})
        for key in sorted(current.keys() | baseline.keys()):
            before, after = baseline.get(key), current.get(key)
            if before == after:
                continue
            action = "added" if before is None else "removed" if after is None else "modified"
            delta = dict(category=category, key=key, action=action, before=before, after=after)
            changes.append(delta)
            if category == "target":
                if key == "python_version":
                    blockers.append(f"CPython ABI changed {before} -> {after}, rebuild native extensions")
            elif category in ("archives", "auxiliary", "ucrt"):
                blockers.append(f"{category}/{key}: Windows pin {action}, review artifact and ABI")
            elif category == "settings":
                if key.startswith(("meson.build/", "pyproject.toml/backend")):
                    blockers.append(f"{key}: build settings changed from {before} to {after}")
            elif category == "spkgs":
                if not after or after["type"] in ("optional", "experimental"):
                    continue
                required_before = before and before["type"] in ("base", "standard")
                if not required_before and not (norm(key) in versions["native"]
                                                or norm(key) in versions["python"]):
                    blockers.append(f"build/pkgs/{key}: new {after['type']} package lacks Windows evidence")
                if not before:
                    before = {}
                prior = before.get("version", "")
                if prior and major_changed(prior, after["version"]):
                    blockers.append(f"build/pkgs/{key}: upstream major version {prior} -> {after['version']}")
                elif prior and after["version"] != prior:
                    warnings.append(f"build/pkgs/{key}: SPKG version changed, Windows pin unchanged")
                elif before and before.get("sha256") != after.get("sha256"):
                    blockers.append(f"build/pkgs/{key}: upstream hash changed without a version change")
                if before.get("directives") != after.get("directives"):
                    blockers.append(f"build/pkgs/{key}: pip directives require review")
                for field in ("depends", "order_only"):
                    for edge in sorted(set(after[field]) - set(before.get(field, []))):
                        if edge.startswith("$") and edge in {"$(PYTHON)", "$(PYTHON_TOOLCHAIN)"}:
                            continue
                        if norm(edge) not in versions["native"] and norm(edge) not in versions["python"]:
                            blockers.append(f"build/pkgs/{key}: new {field} dependency {edge} lacks Windows evidence")
            elif category == "requirements" and after and after["active"] and after["required"]:
                state = report["resolution"][key]
                if state["state"] not in ("compatible", "source_compatible"):
                    blockers.append(f"{key}: {state['reason']}")
                for field in ("modules", "static", "has_headers", "fallback", "method"):
                    if after.get(field) != (before or {}).get(field):
                        blockers.append(f"{key}: changed Meson {field} requires compile/link verification")


def evaluate(args, report):
    if args.out.resolve() == args.lock.resolve():
        raise ValueError("--out must differ from --lock")
    if not args.freeze and not args.lock.is_file():
        raise ValueError(f"missing reviewed dependency baseline {args.lock}")
    previous = load(args.lock) if args.lock.exists() else {}
    if previous and previous.get("schema") != SCHEMA:
        raise ValueError("unsupported dependency baseline schema")
    if not args.freeze and not previous.get("inventory", {}).get("requirements"):
        raise ValueError("empty dependency baseline")
    directory = args.source / "windows"
    if not directory.exists():
        directory = HERE.parent / "windows"
    inventory = windows_locks(directory, report["blockers"])
    target = inventory["target"]
    if target["python_version"] != "3.14":
        report["blockers"].append("native Windows build requires the CPython 3.14 ABI")
    digest = fingerprint(inventory)
    if args.runtime:
        observations = observe_runtime(args.runtime, target)
    elif digest == previous.get("windows_fingerprint"):
        observations = previous.get("runtime_metadata", {})
    else:
        observations = {}
        if previous.get("runtime_metadata"):
            report["blockers"].append("Windows pins changed. Refresh observations with --runtime after rebuilding")
    versions = providers(inventory, observations)
    settings, requirements = {}, {}
    inventory["spkgs"] = spkgs(args.source, target, requirements)
    pyprojects(args.source, target, requirements, settings)
    meson(args.source, requirements, settings)
    inventory.update(settings=settings, requirements=requirements)
    report.update(inventory=inventory, windows_fingerprint=digest, runtime_metadata=observations)
    results = {key: source_requirement(args.source, key, req) or resolve(req, versions)
               for key, req in requirements.items()}
    report["resolution"] = results
    for name, values in observations.get("python", {}).items():
        if len(values) > 1:
            selected = observations.get("module_versions", {}).get(name)
            detail = f" (module declares {selected})" if selected else ""
            report["warnings"].append(f"{name}: multiple versions of installed metadata {values}{detail}")
    counts = Counter()
    for key, result in results.items():
        req = requirements[key]
        if not req["active"]:
            counts["inactive"] += 1
        elif not req["required"]:
            counts["optional"] += 1
        else:
            counts["required_" + result["state"]] += 1
            if result["state"] == "conflict":
                report["blockers"].append(f"{key}: {result['reason']}")
            if result["state"] == "unverified" and key.startswith(
                    ("pyproject.toml/dependencies/", "pyproject.toml/build-system/", "pyproject.toml/requires-python")):
                report["blockers"].append(f"{key}: {result['reason']}")
    if counts["required_unverified"]:
        report["warnings"].append(
            f"{counts['required_unverified']} active declarations lack Windows version evidence. "
            "See resolution. Unchanged baseline gaps still require build and runtime testing.")
    if not args.freeze:
        compare(previous["inventory"], inventory, versions, report)
    report["blockers"] = sorted(set(report["blockers"]))
    report["summary"] = dict(
        **{key: len(values) for key, values in inventory.items() if key != "target"},
        **counts, changes=len(report["changes"]), blockers=len(report["blockers"]),
        observed_python=len(observations.get("python", {})),
        observed_native=len(observations.get("native", {})))
    if report["blockers"]:
        return "blocked"
    if args.freeze:
        write(args.lock, dict(schema=SCHEMA, inventory=inventory, windows_fingerprint=digest,
                              runtime_metadata=observations))
        return "frozen"
    return "passed"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Patched Sage checkout")
    parser.add_argument("--out", type=Path, required=True, help="JSON decision report")
    parser.add_argument("--lock", type=Path, default=HERE / "dependencies-lock.json")
    parser.add_argument("--runtime", type=Path, help="Measure metadata under this native runtime root")
    parser.add_argument("--freeze", action="store_true", help="Manually accept the reviewed current baseline")
    args = parser.parse_args(argv)
    report = dict(schema=SCHEMA, changes=[], blockers=[], warnings=[], summary={})
    try:
        report["status"] = evaluate(args, report)
    except (ValueError, LookupError, TypeError, AttributeError, OSError) as error:
        report.update(status="error")
        report["blockers"].append(f"{type(error).__name__}: {error}")
    if args.out.resolve() != args.lock.resolve():
        write(args.out, report)
    print("Dependencies:", report["status"], json.dumps(report["summary"], sort_keys=True))
    for reason in report["warnings"] + report["blockers"]:
        print(" -", reason)
    return {"passed": 0, "frozen": 0, "blocked": 1, "error": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
