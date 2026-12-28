"""Offline synthetic Meson checkouts for the Windows extension planner."""
from contextlib import redirect_stdout
from argparse import Namespace
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci import extensions as ext


ARITH = """\
extension_data = {
    'first': files('first.pyx', 'extra.cpp'),
    'second': files('second.pyx'),
}
foreach name, pyx : extension_data
  deps = [py_dep, gmp]
  if name.startswith('fir')
    deps += [mpfr]
  elif name in ['second', 'third']
    deps += gmpxx
  endif
  py.extension_module(
    name,
    sources: pyx,
    install: true,
    subdir: 'sage/arith',
    override_options: ['cython_language=cpp'],
    include_directories: [inc_src, include_directories('../ext')],
    dependencies: deps,
  )
endforeach
"""
DIRECT = """\
py.extension_module('extra',
    sources: 'extra.pyx', install: true,
    subdir: 'sage/arith', dependencies: [py_dep, gmp],
    c_args: ['-DEXTRA=1'], link_args: ['-lm'])
"""


def synthetic_pe(name):
    """Only PE metadata and symbol bytes for an offline negative/positive test."""
    buf = bytearray(1024)
    buf[:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 64)
    struct.pack_into("<4sHHIIIHH", buf, 64, b"PE\0\0", 0x8664, 0, 0, 0, 0, 240, 0)
    opt = 88
    struct.pack_into("<H", buf, opt, 0x20B)
    struct.pack_into("<I", buf, opt + 60, 1024)
    struct.pack_into("<I", buf, opt + 108, 16)
    struct.pack_into("<II", buf, opt + 120, 400, 40)
    struct.pack_into("<5I", buf, 400, 0, 0, 0, 512, 0)
    struct.pack_into("<18s", buf, 512, b"libpython3.14.dll\0")
    symbol = ("PyInit_" + name).encode("ascii")
    buf[600:600 + len(symbol)] = symbol
    return buf


class ExtensionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sage = self.root / "src/sage"
        self.arith = self.sage / "arith"
        self.arith.mkdir(parents=True)
        self.meson = self.arith / "meson.build"
        self.lock = self.root / "test.lock"
        self.out = self.root / "report.json"
        self.runtime = self.root / "prefix"
        self.site = self.runtime / "lib/python3.14/site-packages/sage/arith"
        self.site.mkdir(parents=True)
        self.write("src/meson.build", "inc_src = include_directories('.')\n")
        self.write("src/sage/meson.build", "subdir('arith')\n")
        self.write("src/sage/arith/meson.build", ARITH)
        self.write("src/sage/arith/first.pyx", "include 'shared.pxi'\n")
        self.write("src/sage/arith/extra.cpp", '#include "extra.h"\n')
        self.write("src/sage/arith/extra.h", "// header\n")
        self.write("src/sage/arith/shared.pxi", "include 'nested.pxi'\n")
        self.write("src/sage/arith/nested.pxi", "cdef int number\n")
        self.write("src/sage/arith/second.pyx", "from sage.arith.helpers cimport f\n")
        self.write("src/sage/arith/helpers.pxd", "cdef int f()\n")
        self.run_cli("--freeze")

    def write(self, name, content):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def run_cli(self, *args, status=0):
        with redirect_stdout(io.StringIO()) as stdout:
            result = ext.main(["--source", str(self.root), "--out", str(self.out),
                               "--lock", str(self.lock), *map(str, args)])
        self.assertEqual(result, status, stdout.getvalue())
        return json.loads(self.out.read_text(encoding="utf-8"))

    def test_addition_and_conditional_dependencies(self):
        original = self.lock.read_bytes()
        self.meson.write_text(ARITH + DIRECT, encoding="utf-8")
        self.write("src/sage/arith/extra.pyx", "def f(): return 1\n")
        report = self.run_cli()
        self.assertEqual(report["changes"]["added"], ["sage.arith.extra"])
        extra, first, second = report["modules"]
        self.assertEqual(first["language"], "cpp")
        self.assertEqual(first["extra_sources"], ["src/sage/arith/extra.cpp"])
        self.assertEqual(first["include_dirs"], ["src", "src/sage/ext"])
        self.assertEqual(first["dependencies"], ["py_dep", "gmp", "mpfr"])
        self.assertEqual(second["dependencies"], ["py_dep", "gmp", "gmpxx"])
        self.assertEqual(extra["compile_args"], ["-DEXTRA=1"])
        self.assertEqual(extra["link_args"], ["-lm"])
        self.assertEqual(self.lock.read_bytes(), original)
        self.run_cli("--freeze")
        self.assertEqual(self.run_cli()["changes"]["added"], [])

    def test_rename_remove_and_new_dependency_require_review(self):
        self.meson.write_text(ARITH.replace("'first':", "'changed':").replace(
            "deps = [py_dep, gmp]", "deps = [py_dep, newdep]"), encoding="utf-8")
        report = self.run_cli(status=1)
        self.assertEqual(report["changes"]["removed"], ["sage.arith.first"])
        self.assertEqual(report["changes"]["possible_renames"],
                         [{"from": "sage.arith.first", "to": "sage.arith.changed"}])
        self.assertEqual(report["changes"]["new_dependencies"], ["newdep"])

    def test_includes_declarations_headers_and_line_endings(self):
        self.write("src/sage/arith/nested.pxi", "cdef float number\n")
        self.write("src/sage/arith/helpers.pxd", "cdef long f()\n")
        report = self.run_cli()
        self.assertEqual(report["changes"]["modified"], [])
        self.assertEqual(report["changes"]["affected"], ["sage.arith.first", "sage.arith.second"])
        self.assertEqual(report["changes"]["declarations_changed"], ["sage.arith.second"])
        self.assertIn("src/sage/arith/nested.pxi", report["modules"][0]["templates"])
        self.run_cli("--freeze")
        (self.arith / "helpers.pxd").write_bytes(b"cdef long f()\r\n")
        self.write("src/sage/arith/extra.h", "// changed header\n")
        self.assertEqual(self.run_cli()["changes"]["affected"], ["sage.arith.first"])

    def test_duplicate_or_unmapped_target_and_unresolved_include(self):
        self.meson.write_text(ARITH + DIRECT.replace("'extra'", "'FIRST'"), encoding="utf-8")
        self.assertIn("duplicate", self.run_cli(status=2)["blockers"][0])
        self.meson.write_text(ARITH, encoding="utf-8")
        self.write("src/sage/arith/stray.pyx", "")
        self.assertIn("unmapped", self.run_cli(status=2)["blockers"][0])
        (self.arith / "stray.pyx").unlink()
        (self.arith / "nested.pxi").unlink()
        self.assertIn("unresolved", self.run_cli(status=2)["blockers"][0])

    def test_unsupported_target_expression_never_executes(self):
        sentinel = self.root / "executed"
        recipe = ARITH.replace("files('second.pyx')",
                               "run_command('touch', '" + sentinel.as_posix() + "')")
        self.meson.write_text(recipe, encoding="utf-8")
        self.assertIn("unsupported", self.run_cli(status=2)["blockers"][0])
        self.assertFalse(sentinel.exists())

    def test_conditional_declarations_and_missing_generator_output(self):
        for code in ("if not is_windows\n" + ARITH + "endif\n",
                     ARITH + "if external.found()\n" + DIRECT + "endif\n"):
            with self.subTest(code=code):
                self.meson.write_text(code, encoding="utf-8")
                self.assertIn("conditional", self.run_cli(status=2)["blockers"][0])
        self.meson.write_text("gen = custom_target('incomplete')\n" + ARITH, encoding="utf-8")
        self.assertIn("output", self.run_cli(status=2)["blockers"][0])

    def test_mingw_special_cases_and_generator(self):
        self.write("src/sage/meson.build", "subdir('arith')\nsubdir('interfaces')\n"
                   "subdir('modules')\nsubdir('ext/interpreters')\n")
        self.write("src/sage/interfaces/meson.build", """\
extension_data = {'sagespawn': files('sagespawn.pyx')}
foreach name, pyx : extension_data
  if is_windows and name == 'sagespawn'
    pyx = files('sagespawn_windows.pyx')
  endif
  py.extension_module(name, sources: pyx, subdir: 'sage/interfaces', install: true)
endforeach
""")
        self.write("src/sage/interfaces/sagespawn.pyx", "# POSIX")
        self.write("src/sage/interfaces/sagespawn_windows.pyx", "# Windows")
        self.write("src/sage/modules/meson.build", """\
extension_data_cpp = {'vector_mod2_dense': files('vector_mod2_dense.pyx')}
foreach name, pyx : extension_data_cpp
  if is_windows
    continue
  endif
  py.extension_module(name, sources: pyx, subdir: 'sage/modules', install: true)
endforeach
""")
        self.write("src/sage/modules/vector_mod2_dense.pyx", "")
        self.write("src/sage/ext/interpreters/meson.build", """\
interpreters = custom_target('interp', output: ['helper.c', 'wrapper_rr.pyx'],
  command: [py, files('../../../sage_setup/autogen/interpreters/__main__.py'), '@OUTDIR@'])
extension_data = {'wrapper_rr': interpreters[1]}
foreach name, pyx : extension_data
  py.extension_module(name, sources: pyx, subdir: 'sage/ext/interpreters', install: true)
endforeach
""")
        self.write("src/sage_setup/autogen/interpreters/__main__.py", "# sample generator")
        report = self.run_cli()
        targets = {m["name"]: m for m in report["modules"]}
        self.assertTrue(targets["sage.ext.interpreters.wrapper_rr"]["generated"])
        self.assertIn("sage.modules.vector_mod2_dense", targets)
        self.assertEqual(targets["sage.interfaces.sagespawn"]["source"],
                         "src/sage/interfaces/sagespawn_windows.pyx")

    def test_interpreter_move_follows_meson_and_keeps_cbc_review(self):
        self.write("src/sage/meson.build", "subdir('arith')\nsubdir('ext/interpreters')\n")
        name = "src/sage/ext/interpreters/meson.build"
        recipe = """\
interpreters = custom_target('interp', output: ['wrapper_rr.pyx'],
    command: [py, files('ENTRY'), '@OUTDIR@'])
py.extension_module('wrapper_rr', sources: interpreters[0], install: true,
    subdir: 'sage/ext/interpreters')
"""
        old = "src/sage_setup/autogen/interpreters/__main__.py"
        new = "tools/interpreters-autogen/__main__.py"
        self.write(old, "# legacy")
        self.write(name, recipe.replace("ENTRY", "../../../" + old[4:]))
        first = self.run_cli("--freeze")
        self.assertEqual(list(first["generator_inputs"]), [old])
        self.write(name, recipe.replace("ENTRY", "../../../../" + new))
        self.assertIn("missing", self.run_cli(status=2)["blockers"][0])
        self.write(new, "import sys\nfrom pathlib import Path\n"
                   "(Path(sys.argv[1]) / 'wrapper_rr.pyx').write_text('# moved', encoding='utf-8')\n")
        self.write("tools/interpreters-autogen/internal/generator.py", "# generator")
        moved = self.run_cli()
        self.assertTrue(moved["changes"]["generator_changed"])
        self.assertEqual(moved["changes"]["affected"], ["sage.ext.interpreters.wrapper_rr"])
        self.assertEqual(ext.interpreter_generator(self.root), self.root / new)
        self.assertNotIn(old, moved["generator_inputs"])
        self.assertEqual(len(moved["generator_inputs"]), 2)
        from ci.compile_all import Build
        build = Build(Namespace(source=self.root, runtime=self.runtime, plan=self.out,
                                work=self.root / "work", scratch=None, no_install=True))
        build.prepare()
        generated = build.src / "sage/ext/interpreters/wrapper_rr.pyx"
        self.assertEqual(generated.read_text(encoding="utf-8"), "# moved")
        self.write("tools/interpreters-autogen/internal/generator.py", "# modified")
        with self.assertRaisesRegex(ValueError, "generator inputs changed"):
            build.prepare()
        self.write("src/sage/arith/extra.pyx", "# optional CBC backend")
        self.meson.write_text(ARITH + DIRECT.replace("py_dep, gmp", "py_dep, cbc"), encoding="utf-8")
        blocked = self.run_cli(status=1)
        self.assertEqual(blocked["changes"]["new_dependencies"], ["cbc"])
        self.assertTrue(blocked["modules"][0]["optional"])
        self.write(name, recipe.replace("ENTRY", "../../../../tools/unknown/__main__.py"))
        self.assertIn("unsupported interpreter generator", self.run_cli(status=2)["blockers"][0])

    def test_interpreter_sources_relocate_without_weakening_hashes(self):
        from ci.compile_all import normalize_interpreter_notice
        notice = b"Automatically generated by %s.  Do not edit!"
        for directory in ("src/sage_setup/autogen/interpreters", "tools/interpreters-autogen"):
            outputs = []
            for name in ("CI", "User Build"):
                root = self.root / name
                entry = root / directory / "__main__.py"
                gen = entry.parent / "internal/generator.py"
                path = self.root / "wrapper.pyx"
                path.write_bytes(b"# " + notice % str(gen).encode() + b"\r\ncdef int i\r\n")
                normalize_interpreter_notice(path, entry, root)
                outputs.append(path.read_bytes())
                c = self.root / "interp.c"
                c.write_bytes(b"/* " + notice % gen.as_posix().encode() + b" */\nint i;\n")
                normalize_interpreter_notice(c, entry, root)
                self.assertEqual(c.read_bytes(), b"/* " + notice % gen.relative_to(root).as_posix().encode()
                                 + b" */\nint i;\n")
                path.write_bytes(outputs[-1] + str(root).encode())
                with self.assertRaisesRegex(ValueError, "Unexpected checkout path"):
                    normalize_interpreter_notice(path, entry, root)
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(outputs[0], b"# " + notice % gen.relative_to(root).as_posix().encode()
                             + b"\r\ncdef int i\r\n")

    def test_runtime_and_full_build_hashes(self):
        report = self.run_cli()
        manifest = dict(schema_version=1, success=True, installed=True, total=2, built=2, failed=0, modules=[])
        for m in report["modules"]:
            binary = synthetic_pe(m["name"].split(".")[-1])
            filename = "lib/python3.14/site-packages/" + m["binary"]
            (self.runtime / filename).write_bytes(binary)
            manifest["modules"].append(dict(name=m["name"], source=m["source"], status="built",
                                            output=filename, sha256=ext.digest(binary)))
        self.write("build.json", json.dumps(manifest))
        args = ["--runtime", self.runtime, "--build-manifest", self.root / "build.json"]
        self.assertEqual(self.run_cli(*args)["build"]["verified"], 2)
        self.write("build.json", json.dumps(manifest | {"installed": False}))
        self.run_cli(*args, status=1)
        self.write("build.json", json.dumps(manifest))
        bootstrap = self.site.parent / ("_bootstrap" + ext.ABI["suffix"])
        bootstrap.write_bytes(synthetic_pe("_bootstrap"))
        self.run_cli("--runtime", self.runtime)
        self.assertIn("bootstrap", self.run_cli(*args, status=1)["blockers"][0])
        bootstrap.unlink()
        path = self.site / ("first" + ext.ABI["suffix"])
        path.write_bytes(path.read_bytes() + b"changed")
        self.assertEqual(self.run_cli(*args, status=1)["build"]["verified"], 1)
        path.rename(path.with_name("first.abi3.pyd"))
        self.assertIn("unexpected ABI suffix", self.run_cli("--runtime", self.runtime, status=1)["blockers"][0])
        path.with_name("first.abi3.pyd").unlink()
        (self.site / ("stale" + ext.ABI["suffix"])).write_bytes(synthetic_pe("stale"))
        report = self.run_cli("--runtime", self.runtime, status=1)
        self.assertEqual(report["runtime"]["missing"], ["sage.arith.first"])
        self.assertEqual(report["runtime"]["unexpected"], ["sage.arith.stale"])

    def test_failed_freeze_keeps_existing_baseline(self):
        original = self.lock.read_bytes()
        self.write("src/sage/arith/first.pyx", "# changed")
        self.run_cli("--freeze", "--runtime", self.runtime, status=1)
        self.assertEqual(original, self.lock.read_bytes())


if __name__ == "__main__":
    unittest.main()
