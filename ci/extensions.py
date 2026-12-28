"""Discover Sage's compiled targets for the native Windows/UCRT64 build.

The planner reads declarative Meson expressions as data. It never runs a
configure check, imports the checkout, or executes generated code. This is a
deliberately limited reader for Sage's Meson idioms, not a Meson replacement.
Unsupported target expressions fail the build instead of dropping a target.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import struct
import tokenize


ROOT = Path(__file__).resolve().parents[1]
LOCK = Path(__file__).with_name("extensions-lock.json")
ABI = {"implementation": "cp314", "platform": "mingw_x86_64_ucrt_gnu",
       "machine": "AMD64", "suffix": ".cp314-mingw_x86_64_ucrt_gnu.pyd"}
OPTIONAL = set("bliss braiding brial brial_groebner cbc coxeter3 ec homfly mcqd mtx rw sirocco tdlib".split())
NATIVE = {".c", ".cc", ".cpp", ".cxx"}
LINBOX = "sage.libs.linbox.linbox_flint_interface"
AUXILIARY = {"sage._bootstrap"}
# These targets are skipped by upstream for MSVC linker/header problems.
# GCC in UCRT64 supports them and they are mandatory here.
MINGW_REENABLE = {"sage.modules.numpy_util", "sage.modules.vector_mod2_dense",
                  "sage.rings.padics.padic_relaxed_element"}


def joined(base, name):
    path = posixpath.normpath(posixpath.join(base, name))
    if (not path.startswith("src/") and path != "src") or "\\" in path or ":" in path:
        raise ValueError(f"invalid source-relative path {path!r}")
    return path


def flat(value):
    if isinstance(value, (list, tuple)):
        return [item for sub in value for item in flat(sub)]
    return [value]


def statements(text):
    """Join comments and multiline targets without interpreting Meson as code."""
    chunks = []
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        if t.type in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
            continue
        if t.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
            if chunks:
                yield tokenize.untokenize(chunks).strip()
                chunks.clear()
        else:
            chunks.append((t.type, t.string))


def expr(text):
    # Meson uses `arg: value` inside calls and `'key': value` in dictionaries.
    text = re.sub(r"([,(]\s*\w+\s*):", r"\1=", text)
    return ast.parse(text, mode="eval").body


def value(node, env, folder, *, dep=False):
    """Interpret a closed set of scalar, collection and comparison syntax."""
    def get(n):
        return value(n, env, folder, dep=dep)

    if isinstance(node, ast.Constant) and type(node.value) in (str, int):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if dep:
            return node.id
    if isinstance(node, ast.List):
        return [get(n) for n in node.elts]
    if isinstance(node, ast.Dict):
        pairs = [(get(k), get(v)) for k, v in zip(node.keys, node.values)]
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate key in Meson extension dictionary")
        return dict(pairs)
    if isinstance(node, ast.Subscript):
        return get(node.value)[get(node.slice)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return get(node.left) + get(node.right)
    if isinstance(node, ast.BoolOp):
        return (all if isinstance(node.op, ast.And) else any)(get(n) for n in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not get(node.operand)
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        a, b = get(node.left), get(node.comparators[0])
        op = node.ops[0]
        if isinstance(op, ast.Eq):
            return a == b
        if isinstance(op, ast.NotEq):
            return a != b
        if isinstance(op, ast.In):
            return a in b
        if isinstance(op, ast.NotIn):
            return a not in b
    if isinstance(node, ast.Call) and not node.keywords:
        fn = ast.unparse(node.func)
        if fn == "files":
            return [get(x) for x in node.args]
        if fn == "include_directories":
            return [joined(folder, get(x)) for x in node.args]
        if fn == "cc.get_argument_syntax":
            return "gcc"
        if fn == "host_machine.system":
            return "windows"
        if fn in ("name.startswith", "name.endswith") and len(node.args) == 1:
            return getattr(env["name"], node.func.attr)(get(node.args[0]))
    raise ValueError(f"unsupported Meson expression {ast.unparse(node)!r}")


def assignment(line, env, folder):
    m = re.fullmatch(r"(\w+)\s*(\+?=)\s*(.+)", line)
    if not m:
        raise ValueError(f"unsupported extension statement {line!r}")
    var, op, text = m.groups()
    result = value(expr(text), env, folder, dep=var in ("deps", "dependencies"))
    if op == "+=":
        result = (env[var] + flat(result) if isinstance(env[var], list)
                  else env[var] | result if isinstance(env[var], dict) else env[var] + result)
    env[var] = result


def extension(call, env, folder, generated):
    if not isinstance(call, ast.Call) or ast.unparse(call.func) != "py.extension_module":
        raise ValueError("unsupported extension constructor")
    args = {kw.arg: value(kw.value, env, folder, dep=kw.arg == "dependencies")
            for kw in call.keywords}
    unknown = args.keys() - {"sources", "subdir", "include_directories", "dependencies",
                             "override_options", "install", "c_args", "cpp_args",
                             "cython_args", "link_args"}
    if unknown or args.get("install") is not True or len(args) != len(call.keywords):
        raise ValueError(f"unsupported options {sorted(unknown)} or non-installed extension")
    base = value(call.args[0], env, folder)
    name = args["subdir"].rstrip("/").replace("/", ".") + "." + base
    if not re.fullmatch(r"sage(?:\.[A-Za-z_]\w*)+", name):
        raise ValueError(f"invalid extension name {name!r}")
    sources = flat([value(v, env, folder) for v in call.args[1:]] + [args.get("sources", [])])
    pyx = [p for p in sources if p.endswith(".pyx")]
    if len(pyx) != 1:
        raise ValueError(f"expected one Cython source for {name}, got {sources}")
    src = joined(folder, pyx[0])
    extra, headers = [], []
    for filename in sources:
        if filename == pyx[0]:
            continue
        path = joined(folder, filename)
        if Path(filename).suffix in NATIVE:
            extra.append(path)
        elif filename.endswith((".h", ".hpp")):
            headers.append(path)
        else:
            raise ValueError(f"unknown source kind {filename!r} for {name}")
    def items(key):
        items = flat(args.get(key, []))
        if any(not isinstance(item, str) for item in items):
            raise ValueError(f"invalid list of {key} in {name}")
        return items
    opts = dict(opt.split("=", 1) for opt in items("override_options"))
    language = opts.get("cython_language", "c")
    if language not in ("c", "cpp") or opts.keys() - {"cython_language", "cpp_std", "c_std"}:
        raise ValueError(f"unsupported compiler options {opts}")
    deps = list(dict.fromkeys(items("dependencies")))
    mod = dict(name=name, source=src, meson_file=folder + "/meson.build",
               language=language, extra_sources=extra, headers=headers,
               generated=src in generated, dependencies=deps,
               optional=bool(OPTIONAL.intersection(deps)),
               include_dirs=items("include_directories"), compile_args=items(language + "_args"),
               link_args=items("link_args"), cython_args=items("cython_args"), options=opts)
    if name == LINBOX:
        mod.update(overlay="windows/linbox_flint_windows.pyx", language="c",
                   dependencies=["py_dep", "flint", "gmp"], options={}, compile_args=[])
    return mod


def target_block(block, env, folder, generated):
    active = True
    stack = []
    for line in block:
        if line.startswith("if "):
            enabled = active and value(expr(line[3:]), env, folder)
            stack.append([active, enabled])
            active = enabled
        elif line.startswith("elif ") or line == "else":
            parent, taken = stack[-1]
            active = parent and not taken and (line == "else" or value(expr(line[5:]), env, folder))
            stack[-1][1] |= active
        elif line == "endif":
            active = stack.pop()[0]
        elif active:
            if line == "continue":
                if folder[4:].replace("/", ".") + "." + env["name"] not in MINGW_REENABLE:
                    return
            elif re.match(r"py\s*\.\s*extension_module\b", line):
                yield extension(expr(line), env, folder, generated)
            else:
                assignment(line, env, folder)
    if stack:
        raise ValueError("unbalanced target condition")


def read_meson(file, root, includes, generated):
    folder = file.parent.relative_to(root).as_posix()
    lines = list(statements(file.read_text(encoding="utf-8")))
    env = dict(includes, true=True, false=False, is_windows=True, boost_cpp17_compatible=True,
               # planarity-compat.h performs __has_include detection under GCC.
               planarity_compile_args=[])
    i = depth = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("if "):
            depth += 1
            continue
        if line == "endif":
            if depth == 0:
                raise ValueError("unmatched top-level endif")
            depth -= 1
            continue
        if depth and ("extension_module" in line or re.match(
                r"(?:\w+\s*=\s*custom_target\b|(?:extension_data\w*|dependencies|deps)\s*\+?=)", line)):
            raise ValueError("conditional top-level extension declarations require review")
        if re.match(r"\w+\s*=\s*custom_target\b", line):
            var, code = line.split("=", 1)
            call = expr(code.strip())
            outputs = [k.value for k in call.keywords if k.arg == "output"]
            if len(outputs) != 1:
                raise ValueError("custom_target needs a single output declaration")
            env[var.strip()] = flat(value(outputs[0], env, folder))
            for output in env[var.strip()]:
                generated.add(joined(folder, output))
        elif re.match(r"(?:\w+\s*\+?=\s*\{|(?:extension_data\w*|dependencies|deps)\s*\+?=)", line):
            assignment(line, env, folder)
        elif line.startswith("foreach "):
            end = lines.index("endforeach", i)
            block = lines[i:end]
            i = end + 1
            if any("extension_module" in row for row in block):
                if depth:
                    raise ValueError("conditional top-level extension loops require review")
                m = re.fullmatch(r"foreach\s+(\w+)\s*,\s*(\w+)\s*:\s*(\w+)", line)
                if not m:
                    raise ValueError(f"unsupported extension loop {line}")
                key, elem, mapping = m.groups()
                for name, sources in env[mapping].items():
                    yield from target_block(block, {**env, key: name, elem: sources}, folder, generated)
        elif "extension_module" in line:
            yield from target_block([line], env, folder, generated)
    if depth:
        raise ValueError("unbalanced top-level condition")


def discover(root):
    root = Path(root).resolve()
    sage = root / "src/sage"
    inc = {}
    generated = set()
    todo = [sage / "meson.build"]
    seen = set()
    while todo:
        file = todo.pop()
        if file in seen:
            raise ValueError(f"duplicate Meson subdirectory {file}")
        seen.add(file)
        text = file.read_text(encoding="utf-8")
        for d in re.findall(r"^\s*subdir\s*\(\s*'([^']+)'\s*\)", text, re.M):
            sub = (file.parent / d / "meson.build").resolve()
            if not sub.is_relative_to(sage):
                raise ValueError(f"subdir outside Sage tree: {d}")
            todo.append(sub)
    for file in sorted(seen | {root / "src/meson.build"}):
        if file.exists():
            text = file.read_text(encoding="utf-8")
            for var, d in re.findall(r"^(\w+)\s*=\s*include_directories\(\s*'([^']+)'\s*\)", text, re.M):
                inc[var] = joined(file.parent.relative_to(root).as_posix(), d)
    modules = {}
    for file in sorted(seen):
        if "extension_module" not in file.read_text(encoding="utf-8"):
            continue
        try:
            for m in read_meson(file, root, inc, generated):
                key = m["name"].casefold()
                if key in modules:
                    raise ValueError(f"duplicate Windows module {m['name']}")
                modules[key] = m
        except (KeyError, IndexError, ValueError, TypeError, SyntaxError, tokenize.TokenError) as err:
            raise ValueError(f"{file.relative_to(root)}: {err}") from err
    if not modules:
        raise ValueError("empty Meson extension plan")
    return {"schema_version": 1, "abi": ABI, "modules": sorted(modules.values(), key=lambda m: m["name"]),
            "generated_files": sorted(generated)}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj):
    return digest(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def interpreter_generator(source):
    """Choose the reviewed entry point specified by Sage's Meson recipe."""
    directory = "src/sage/ext/interpreters"
    meson = source / directory / "meson.build"
    targets = [expr(s.split("=", 1)[1].strip()) for s in statements(meson.read_text(encoding="utf-8"))
               if re.match(r"interpreters\s*=\s*custom_target\b", s)]
    commands = [kw.value for call in targets for kw in call.keywords if kw.arg == "command"]
    if len(targets) != 1 or len(commands) != 1:
        raise ValueError("expected one interpreter generator command")
    command = flat(value(commands[0], {"py": "py"}, directory))
    for path in ("src/sage_setup/autogen/interpreters/__main__.py",
                 "tools/interpreters-autogen/__main__.py"):
        if command == ["py", posixpath.relpath(path, directory), "@OUTDIR@"]:
            entry = source / path
            if not entry.is_file() or entry.resolve() != source.resolve() / path:
                raise ValueError(f"missing or redirected interpreter source generator {path}")
            return entry
    raise ValueError(f"unsupported interpreter generator command {command}")


def generator_inputs(entry, source):
    return {p.relative_to(source).as_posix(): digest(p.read_bytes().replace(b"\r\n", b"\n"))
            for p in sorted(entry.parent.rglob("*.py"))}


def hash_inputs(source, plan):
    """Record sources, literal Cython includes and local declaration dependencies.

    This tracks changes for review. Full builds always compile every target,
    even if it is not listed as changed. The compiler remains authoritative
    for conditional preprocessor includes and third-party declarations.
    """
    sage = source / "src/sage"
    generated = set(plan["generated_files"])
    contents = {}
    types = NATIVE | {".pyx", ".pxd", ".pxi", ".h", ".hpp", ".hh", ".hxx", ".inl"}
    for file in sorted(sage.rglob("*")):
        if file.suffix not in types:
            continue
        rel = file.relative_to(source).as_posix()
        if rel not in generated:
            contents[rel] = file.read_bytes().replace(b"\r\n", b"\n")
    sources = {m["source"] for m in plan["modules"]}
    pyx = {p for p in contents.keys() | generated if p.endswith(".pyx")}
    if "src/sage/interfaces/sagespawn_windows.pyx" in sources:
        pyx.discard("src/sage/interfaces/sagespawn.pyx")
    if pyx - sources:
        raise ValueError(f"unmapped Cython sources: {sorted(pyx - sources)}")
    available = contents.keys() | generated
    generator = {}
    if any(m["generated"] for m in plan["modules"]):
        generator = generator_inputs(interpreter_generator(source), source)
    plan["generator_inputs"] = generator
    for m in plan["modules"]:
        missing = {m["source"], *m["extra_sources"], *m["headers"]} - available
        if missing:
            raise ValueError(f"{m['name']}: missing sources: {sorted(missing)}")
        if "overlay" in m:
            contents[m["overlay"]] = (ROOT / m["overlay"]).read_bytes().replace(b"\r\n", b"\n")
    hashes = {k: digest(v) for k, v in contents.items()}
    for path in generated:
        hashes[path] = fingerprint(generator) if "/interpreters/" in path else "generated"
    edges = defaultdict(set)
    by_basename = defaultdict(list)
    for p in hashes:
        by_basename[posixpath.basename(p)].append(p)
    for path, raw in contents.items():
        folder = posixpath.dirname(path)
        text = raw.decode("utf-8", errors="replace")
        if path.endswith((".pxd", ".pyx", ".pxi")):
            for inc in re.findall(r"""(?m)^[ \t]*include\s+['"]([^'"]+)['"]""", text):
                for candidate in (posixpath.normpath(folder + "/" + inc), "src/" + inc):
                    if candidate in hashes:
                        edges[path].add(candidate)
                        break
                else:
                    raise ValueError(f"{path}: unresolved Cython include {inc!r}")
            for target in re.findall(r"(?m)^[ \t]*(?:from\s+([\w.]+)\s+cimport|cimport\s+([\w.]+))", text):
                name = target[0] or target[1]
                if name.startswith("."):
                    dots = len(name) - len(name.lstrip("."))
                    rel = "../" * (dots - 1) + name[dots:].replace(".", "/")
                    dep = posixpath.normpath(folder + "/" + rel)
                else:
                    dep = "src/" + name.replace(".", "/")
                for suffix in (".pxd", "/__init__.pxd"):
                    if dep + suffix in hashes:
                        edges[path].add(dep + suffix)
                        break
        for header in re.findall(r"""(?m)^[ \t]*(?:cdef\s+extern\s+from\s+|#\s*include\s*)["']([^'"]+)["']""", text):
            for candidate in (posixpath.normpath(folder + "/" + header), "src/" + header):
                if candidate in hashes:
                    edges[path].add(candidate)
                    break
            else:
                if len(by_basename[header]) == 1:
                    edges[path].add(by_basename[header][0])
    for m in plan["modules"]:
        primary = m.get("overlay", m["source"])
        files = {primary, *m["extra_sources"], *m["headers"]}
        pxd = m["source"][:-4] + ".pxd"
        if pxd in hashes:
            files.add(pxd)
        pending = list(files)
        while pending:
            for dep in edges[pending.pop()] - files:
                files.add(dep)
                pending.append(dep)
        m["templates"] = sorted(p for p in files if p.endswith(".pxi"))
        m["source_sha256"] = hashes[primary]
        m["inputs_sha256"] = fingerprint({p: hashes[p] for p in files})
        m["declarations_sha256"] = fingerprint({p: hashes[p] for p in files if p.endswith(".pxd")})
        m["binary"] = m["name"].replace(".", "/") + ABI["suffix"]
    plan["input_files"] = dict(sorted(hashes.items()))


def snapshot(plan):
    targets = {}
    for m in plan["modules"]:
        # The module path and the hash of the actual source are retained
        # separately so a move is distinguishable from a content change.
        targets[m["name"]] = {
            "source": m["source"], "source_sha256": m["source_sha256"],
            "inputs_sha256": m["inputs_sha256"], "declarations_sha256": m["declarations_sha256"],
            "recipe_sha256": fingerprint({k: v for k, v in m.items()
                                          if not k.endswith("_sha256") and k != "templates"}),
        }
    return {"schema_version": 1, "abi": plan["abi"], "modules": targets,
            "dependencies": sorted({d for m in plan["modules"] for d in m["dependencies"]}),
            "input_files": plan["input_files"], "generator_inputs": plan["generator_inputs"]}


def compare(previous, current):
    if previous["schema_version"] != 1 or not previous["modules"]:
        raise ValueError("invalid or empty extensions baseline")
    old, new = previous["modules"], current["modules"]
    added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    def altered(key):
        return sorted(n for n in old.keys() & new.keys() if old[n][key] != new[n][key])
    relocations = []
    for before in removed:
        same = [n for n in added if old[before]["source"] == new[n]["source"]
                or old[before]["source_sha256"] == new[n]["source_sha256"]]
        if len(same) == 1:
            relocations.append({"from": before, "to": same[0]})
    a, b = previous["input_files"], current["input_files"]
    changed = {"added": added, "removed": removed, "possible_renames": relocations,
               "moved_sources": altered("source"), "modified": altered("source_sha256"),
               "recipe_changed": altered("recipe_sha256"), "affected": altered("inputs_sha256"),
               "declarations_changed": altered("declarations_sha256"),
               "new_dependencies": sorted(set(current["dependencies"]) - set(previous["dependencies"])),
               "files_added": sorted(b.keys() - a.keys()), "files_removed": sorted(a.keys() - b.keys()),
               "files_changed": sorted(k for k in a.keys() & b.keys() if a[k] != b[k]),
               "generator_changed": previous["generator_inputs"] != current["generator_inputs"]}
    blockers = []
    if removed:
        blockers.append(f"removed or renamed modules: {removed}")
    if changed["new_dependencies"]:
        blockers.append(f"new dependencies require Windows mappings: {changed['new_dependencies']}")
    if previous["abi"] != current["abi"]:
        blockers.append("target Python ABI changed")
    return changed, blockers


def check_runtime(directory, plan):
    # Use the project's PE reader without importing any runtime modules.
    import importlib.util
    spec = importlib.util.spec_from_file_location("pe_audit", ROOT / "windows/pe_audit.py")
    pe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pe)
    sage = directory / "lib/python3.14/site-packages/sage"
    if not sage.is_dir():
        raise ValueError(f"missing native runtime package {sage}")
    expected = {m["name"] for m in plan["modules"]}
    seen = {}
    errors = []
    for path in sorted(sage.rglob("*.pyd")):
        rel = path.relative_to(sage.parent)
        name = ".".join((*rel.parent.parts, path.name.split(".")[0]))
        if name in seen:
            errors.append(f"{name}: duplicate binaries")
        if rel.as_posix() != name.replace(".", "/") + ABI["suffix"]:
            errors.append(f"{name}: unexpected ABI suffix {path.name}")
        item = pe.inspect_file(path)
        if not item or item.get("machine") != "x64":
            errors.append(f"{name}: invalid x64 PE image")
            continue
        imports = sorted(set(item["direct"] + item["delayed"]))
        python = [dll for dll in imports if re.match(r"(lib)?python\d", dll)]
        if python != ["libpython3.14.dll"]:
            errors.append(f"{name}: Python DLL mismatch {python}")
        if {"msys-2.0.dll", "cygwin1.dll"}.intersection(imports):
            errors.append(f"{name}: POSIX emulation DLL linked")
        if any(not dll.endswith(".dll") for dll in imports):
            errors.append(f"{name}: unexpected DLL suffix in import table")
        data = path.read_bytes()
        if b"PyInit_" + name.rsplit(".", 1)[-1].encode("ascii") + b"\0" not in data:
            errors.append(f"{name}: missing Python initialization symbol")
        seen[name] = {"path": rel.as_posix(), "sha256": digest(data), "imports": imports}
    missing = sorted(expected - seen.keys())
    unexpected = sorted(seen.keys() - expected - AUXILIARY)
    if missing:
        errors.append(f"missing runtime extensions: {missing}")
    if unexpected:
        errors.append(f"unexpected or stale runtime extensions: {unexpected}")
    return {"binaries": seen, "missing": missing, "unexpected": unexpected,
            "auxiliary": sorted((AUXILIARY & seen.keys()) - expected)}, errors


def check_build(manifest, plan):
    """Require one successful build record per planned and deployed target."""
    expected = {m["name"]: m for m in plan["modules"]}
    installed = plan["runtime"]["binaries"]
    errors = []
    records = {}
    if (manifest.get("schema_version") != 1 or manifest.get("success") is not True
            or manifest.get("installed") is not True
            or manifest.get("total") != len(expected) or manifest.get("built") != len(expected)
            or manifest.get("failed") != 0):
        errors.append("invalid or incomplete full build totals")
    if plan["runtime"].get("auxiliary"):
        errors.append("third-party bootstrap present after full build")
    for record in manifest["modules"]:
        name = record["name"]
        if name in records:
            errors.append(f"{name}: duplicate build record")
        records[name] = record
    for name in sorted(records.keys() - expected.keys()):
        errors.append(f"{name}: unexpected build record")
    verified = 0
    for name, module in expected.items():
        record = records.get(name, {})
        if record.get("status") != "built":
            errors.append(f"{name}: missing successful build record")
            continue
        if record.get("source", "").replace("\\", "/") != module["source"]:
            errors.append(f"{name}: build source differs from plan")
            continue
        binary = installed.get(name, {})
        output = "lib/python3.14/site-packages/" + name.replace(".", "/") + ABI["suffix"]
        if record.get("output", "").replace("\\", "/") != output:
            errors.append(f"{name}: build output differs from plan")
            continue
        if not binary.get("sha256") or binary["sha256"] != record.get("sha256"):
            errors.append(f"{name}: installed binary differs from full build")
            continue
        verified += 1
    return {"records": len(records), "verified": verified}, errors


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Patched Sage checkout")
    parser.add_argument("--out", type=Path, required=True, help="Plan and audit report")
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--runtime", type=Path, help="Verify installed Win64 extension names and ABI")
    parser.add_argument("--build-manifest", type=Path, help="Compare installed hashes to full-build.json")
    parser.add_argument("--freeze", action="store_true", help="Explicitly accept this reviewed source baseline")
    args = parser.parse_args(argv)
    if args.out.resolve() in {args.lock.resolve(), LOCK.resolve()}:
        parser.error("report and reviewed baseline must be distinct")
    if args.build_manifest and not args.runtime:
        parser.error("--build-manifest requires --runtime")
    plan = dict(schema_version=1, modules=[], blockers=[], changes={}, summary={}, warnings=[])
    try:
        source = args.source.resolve()
        plan.update(discover(source))
        hash_inputs(source, plan)
        current = snapshot(plan)
        if not args.freeze:
            old = json.loads(args.lock.read_text(encoding="utf-8-sig"))
            plan["changes"], plan["blockers"] = compare(old, current)
        if args.runtime:
            plan["runtime"], errors = check_runtime(args.runtime, plan)
            plan["blockers"].extend(errors)
        if args.build_manifest:
            manifest = json.loads(args.build_manifest.read_text(encoding="utf-8-sig"))
            plan["build"], errors = check_build(manifest, plan)
            plan["blockers"].extend(errors)
        mods = plan["modules"]
        plan["summary"] = dict(modules=len(mods), generated=sum(m["generated"] for m in mods),
                               cpp=sum(m["language"] == "cpp" for m in mods),
                               added=len(plan["changes"].get("added", [])),
                               removed=len(plan["changes"].get("removed", [])),
                               affected=len(plan["changes"].get("affected", [])),
                               dependencies=len(current["dependencies"]), blockers=len(plan["blockers"]))
        if plan["blockers"]:
            plan["status"] = "blocked"
        elif args.freeze:
            write(args.lock, current)
            plan["status"] = "frozen"
        else:
            plan["status"] = "passed"
    except (ValueError, LookupError, TypeError, AttributeError, OSError, struct.error) as error:
        plan["status"] = "error"
        plan["blockers"].append(f"{type(error).__name__}: {error}")
    write(args.out, plan)
    print("Extensions:", plan["status"], json.dumps(plan["summary"], sort_keys=True))
    for reason in plan["blockers"]:
        print(" -", reason)
    return {"passed": 0, "frozen": 0, "blocked": 1, "error": 2}[plan["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
