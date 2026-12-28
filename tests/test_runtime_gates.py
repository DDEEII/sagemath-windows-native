"""Offline tests of the Windows test runner, using the host Python only."""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci import test_runtime as driver


class RuntimeTest(unittest.TestCase):
    version = "11.1.beta0"
    distribution = "11.1b0+windows.ucrt64"
    site = "lib/python3.14/site-packages/"
    pyd = site + "sage/matrix/example.cp314-mingw_x86_64_ucrt_gnu.pyd"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "private"
        self.out = self.root / "reports"
        self.out.mkdir()
        self.rt = self.root / "runtime"
        self.src = self.root / "source"
        self.put(self.rt / "sage.exe")
        self.put(self.rt / self.pyd)
        self.put(self.src / "windows/regression.py")
        self.put(self.src / "windows/tests/test.py")
        self.put(self.src / "VERSION.txt", self.version)
        self.script = f"version = {self.version!r}\n"
        self.put(self.src / "src/sage/version.py", self.script)
        self.installed = self.rt / self.site / "sage/version.py"
        self.put(self.installed, self.script)
        self.marker = self.rt / "share/sage/windows-build.json"
        self.record = dict(schema_version=1, scope="all-sage-extensions", sage_extensions=1,
                           source=dict(sage_version=self.version, distribution_version=self.distribution,
                                       version_py_sha256=sha256(self.script.encode()).hexdigest()))
        if "SystemRoot" not in os.environ:
            env = patch.dict(os.environ, {"SystemRoot": str(self.root / "Windows")})
            env.start()
            self.addCleanup(env.stop)

    def put(self, path, text=""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def identity(self, distribution=None):
        info = dict(version=self.version, distribution=distribution or self.distribution)
        return driver.validate_identity(self.src, self.rt, self.version, info)

    def test_metadata(self):
        self.assertNotIn("scope", self.identity("11.1b0"))
        with self.assertRaisesRegex(ValueError, "Missing Windows build record"):
            self.identity()
        self.put(self.marker, json.dumps(self.record))
        self.assertEqual(self.identity()["scope"], "all-sage-extensions")
        self.put(self.marker, json.dumps(dict(self.record, scope="incremental")))
        self.assertEqual(self.identity()["scope"], "incremental")
        self.put(self.installed, "version = '11.0'")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.identity()

    def test_stale_build_record(self):
        for field, value in [("schema_version", 2), ("scope", "other"), ("sage_extensions", 2),
                             ("sage_version", "11.0"), ("distribution_version", "11.1b0"),
                             ("version_py_sha256", "0" * 64)]:
            row = deepcopy(self.record)
            (row if field in row else row["source"])[field] = value
            self.put(self.marker, json.dumps(row))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.identity()
        self.put(self.marker, "{")
        with self.assertRaises(ValueError):
            self.identity()

    def suite(self, name, data):
        return driver.validate_suite(name, data, self.version, self.rt)

    def test_required_cases(self):
        self.assertEqual(len(driver.ACCEPT), 16)
        self.assertEqual(len(driver.REGRESS), 32)
        for name in ("regression", "accept"):
            if name == "regression":
                cases = [dict(test=test, passed=True, exit_code=0) for test in sorted(driver.REGRESS)]
                data = dict(cases=cases)
                key = "test"
            else:
                cases = [dict(case=test, status="passed", exit_code=0, version=self.version)
                         for test in sorted(driver.ACCEPT)]
                data = dict(checks=cases, failed=0, expected_version=self.version)
                key = "case"
            data.update(passed=len(cases), total=len(cases), pending=0)
            self.assertEqual(self.suite(name, data)["passed"], len(cases))
            original = cases[0].copy()
            for change in [{key: cases[1][key]}, {key: "new"}, {"exit_code": 7},
                           {"status": "timeout", "passed": False}]:
                cases[0] = dict(original, **change)
                with self.subTest(suite=name, change=change), self.assertRaises(ValueError):
                    self.suite(name, data)
            cases[0] = dict(original, version="11.0")
            if name == "accept":
                with self.assertRaises(ValueError):
                    self.suite(name, data)
            cases.pop(0)
            data.update(passed=len(cases), total=len(cases))
            with self.assertRaisesRegex(ValueError, "Missing cases"):
                self.suite(name, data)

    def test_imports(self):
        module = dict(name="sage.matrix.example", step="passed", file=self.pyd)
        batch = dict(id="1", size=1, exit_code=0, timeout=False, version=self.version)
        data = dict(total=1, passed=1, pending=0, failed=0, abnormal_batches=0,
                    errors={}, modules=[module], batches=[batch])
        self.assertEqual(self.suite("imports", data)["passed"], 1)
        for field, value in [("pending", 1), ("abnormal_batches", 1), ("errors", {"a": "b"}),
                             ("batches", [dict(batch, timeout=True)]), ("batches", [dict(batch, version="11.0")]),
                             ("batches", [dict(batch, exit_code=1)]), ("batches", [dict(batch, size=2)]),
                             ("modules", [dict(module, step="failed")]), ("modules", [dict(module, file="old")]),
                             ("modules", [dict(module, name="wrong")])]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.suite("imports", dict(data, **{field: value}))
        self.put(self.rt / self.site / "sage/other/__init__.pyd")
        self.assertIn("sage.other", dict(driver.extensions(self.rt)).values())
        with self.assertRaisesRegex(ValueError, "count"):
            self.suite("imports", data)

    def test_pe_audit(self):
        images = {f: {"machine": "x64"} for f in ("sage.exe", "bin/sage.exe", "bin/python-utf8.exe", self.pyd)}
        images[self.site + "pip/_vendor/distlib/t64-arm.exe"] = {"machine": "arm64"}
        stats = dict(pe_count=len(images), msys_or_cygwin=0, missing_dlls=0, parse_errors=0)
        data = dict(summary=stats, mode="all-files", images=images, forbidden_imports={}, missing={}, errors={})
        self.assertEqual(self.suite("pe-audit", data), stats)
        for field in ("forbidden_imports", "missing", "errors"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.suite("pe-audit", dict(data, **{field: {"bad.dll": []}}))
        with self.assertRaises(ValueError):
            self.suite("pe-audit", dict(data, mode="quick"))
        images[self.pyd] = {"machine": "x86"}
        with self.assertRaisesRegex(ValueError, "architecture"):
            self.suite("pe-audit", data)
        images.pop(self.pyd)
        stats["pe_count"] -= 1
        with self.assertRaisesRegex(ValueError, "Missing PE"):
            self.suite("pe-audit", data)

    def test_doctest_evidence(self):
        ok = "    [42 tests, 0.1s wall]\nAll tests passed!\n"
        self.assertEqual(driver.doctest_count(ok)["passed"], 42)
        for text in ("", "All tests passed!", ok.replace("42", "0"), ok * 2, ok.splitlines()[0]):
            with self.subTest(text=text), self.assertRaises(ValueError):
                driver.doctest_count(text)
        xml = self.work / "result.xml"
        cases = [f'<testcase classname="{module[:-3].replace("/", ".")}"/>' for module in driver.DOCS]
        self.put(xml, "<testsuite>" + "".join(cases) + "</testsuite>")
        self.assertEqual(driver.pytest_counts(xml)["passed"], len(driver.DOCS))
        for content in ("", "".join(cases[1:]), "<testcase><skipped/></testcase>",
                        "<testcase><failure/></testcase>", "<testcase><error/></testcase>"):
            self.put(xml, f"<testsuite>{content}</testsuite>")
            with self.assertRaises(ValueError):
                driver.pytest_counts(xml)

    def test_environment_and_reports(self):
        inherited = dict(PATH="bad", PYTHONPATH="bad", PYTHONOPTIMIZE="2", GITHUB_TOKEN="bad")
        with patch.dict(os.environ, inherited):
            env = driver.clean_env(self.work)
        self.assertTrue(all(k not in env for k in inherited if k != "PATH"))
        system = Path(os.environ["SystemRoot"])
        self.assertEqual(env["PATH"].split(os.pathsep), [str(system / "System32"), str(system)])
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")
        for key in ("USERPROFILE", "APPDATA", "DOT_SAGE", "TEMP", "JUPYTER_RUNTIME_DIR"):
            self.assertTrue(Path(env[key]).is_relative_to(self.work) and Path(env[key]).is_dir())
        self.put(self.work / "test_example_notebook/example.json", "[]")
        self.put(self.work / "test_example_notebook/result.log", "OK")
        self.put(self.work / "test_example_notebook/private.log", "private")
        self.put(self.work / "test_example_notebook/jupyter_runtime_dir/key.json", "private")
        driver.collect("regression", self.work, self.out)
        self.put(self.work / "accept-logs/check/log.txt", "OK")
        self.put(self.work / "imports-logs/batch/console.log", "OK")
        driver.collect("accept", self.work, self.out)
        driver.collect("imports", self.work, self.out)
        files = {f.name for f in self.out.rglob("*") if f.is_file()}
        self.assertEqual(files, {"notebook.json", "result.log", "log.txt", "console.log"})

    def test_subprocess(self):
        for name, script, timeout, status in [
                ("ok", "print(42)", 15, "passed"),
                ("failed", "raise SystemExit(7)", 15, "failed"),
                ("invalid", "print('not a number')", 15, "failed"),
                ("slow", "import time; time.sleep(120)", 0.25, "timeout")]:
            row = driver.run_stage(name, [sys.executable, "-I", "-B", "-c", script],
                                   timeout, self.work, self.out, int)
            self.assertEqual(row["status"], status, row)
            self.assertTrue((self.out / row["log"]).is_file())
            if name == "ok":
                self.assertEqual(row["result"], 42)
            if name == "failed":
                self.assertEqual(row["exit_code"], 7)
            if name == "slow":
                self.assertIsNotNone(row["exit_code"])
                self.assertLess(row["seconds"], 40)

    @unittest.skipUnless(sys.platform == "win32", "Native Windows only")
    def test_main(self):
        args = ["--source", str(self.src), "--runtime", str(self.rt), "--out", str(self.out)]
        for problem, count in [(None, 9), ("version", 1), ("metadata", 2), ("imports", 9)]:
            def execute(name, *args):
                status = "timeout" if problem == name else "passed"
                return dict(name=name, log=name + ".log", status=status, seconds=0)
            with patch.object(driver, "run_stage", execute), redirect_stdout(io.StringIO()):
                code = driver.main(args)
            report = json.loads((self.out / "summary.json").read_bytes())
            self.assertEqual(code, int(problem is not None))
            self.assertEqual(len(report["stages"]), count)
            self.assertEqual(report["version"], self.version)
            self.assertEqual(report["status"], "failed" if problem else "passed")
            self.assertEqual(report["pending"], len(driver.STAGES) - count)


if __name__ == "__main__":
    unittest.main()
