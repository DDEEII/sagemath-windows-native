"""Offline verification of the extension-only distribution boundary."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci import overlay


class OverlayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.name = "sage.example"
        self.path = (overlay.SITE / ("sage/example" + overlay.SUFFIX)).as_posix()
        self.bin = self.root / self.path
        self.bin.parent.mkdir(parents=True)
        self.bin.write_bytes(b"extension fixture")
        self.row = dict(name=self.name, source="src/sage/example.pyx", output=self.path,
                        source_sha256="1"*64, generated_sha256="2"*64, sha256=overlay.sha(self.bin),
                        bytes=self.bin.stat().st_size, status="built")
        self.data = dict(schema_version=1, installed=True, success=True, failed=0,
                         total=1, built=1, plan_sha256="3"*64, modules=[self.row])
        self.report = self.root / overlay.REPORT
        self.expected = overlay.targets([self.row.copy()])
        self.write()
        self.fixture = self.root / "port"
        self.fixture.mkdir()
        for name in overlay.NOTICES:
            (self.fixture / name).write_text("test notice\n", encoding="utf-8")
        self.lock = self.fixture / "lock.json"
        self.lock.write_text(json.dumps({"modules": {self.name: {}}}), encoding="utf-8")
        self.marker = self.root / overlay.MARKER
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text(json.dumps(dict(scope="all-sage-extensions", sage_extensions=1,
                                               report_sha256=overlay.sha(self.report))), encoding="utf-8")

    def write(self):
        self.report.write_text(json.dumps(self.data), encoding="utf-8")

    def fake_pe(self, root, plan):
        return dict(binaries={self.name: {"sha256": overlay.sha(root / self.path)}}), []

    def test_exact_file_set(self):
        self.assertEqual(set(self.expected), {self.path})
        for name in ("other.module", "sage._bootstrap", "sage../evil", "sage.a/b", "sage.a:pyd",
                     "sage..module", r"sage.a\b", "sage."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                overlay.targets([{"name": name}])
        with self.assertRaises(ValueError):
            overlay.targets([self.row, self.row])
        with self.assertRaises(ValueError):
            overlay.targets([self.row, dict(self.row, name="sage.Example")])

    def test_json_rejects_duplicate_keys(self):
        self.report.write_text('{"success":false,"success":true}', encoding="utf-8")
        with self.assertRaises(ValueError):
            overlay.load(self.report)

    def test_reviewed_plan(self):
        recipe = dict(schema_version=1, status="passed", blockers=[], abi=overlay.extensions.ABI,
                      modules=[self.row], generated_files=["src/sage/modular/arithgroup/farey_symbol.h"])
        self.assertEqual(overlay.reviewed_targets(recipe), self.expected)
        for invalid in ({"status": "blocked"}, {"blockers": ["unexpected new dependency"]},
                        {"generated_files": ["src/sage/../outside.pyx"]},
                        {"modules": [self.row | {"source": "src/sage/../outside.pyx"}]},
                        {"modules": [self.row | {"overlay": "windows/../outside.pyx"}]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                overlay.reviewed_targets(recipe | invalid)

    def test_incomplete_or_tampered_build(self):
        def check():
            return overlay.check_payload(self.root, self.report, self.expected)

        with patch.object(overlay.extensions, "check_runtime", self.fake_pe):
            self.assertEqual(check()["total"], 1)
            for override in ({"installed": False}, {"failed": 1}, {"success": False}, {"built": 0},
                             {"modules": [self.row, self.row]}, {"modules": []}):
                self.report.write_text(json.dumps(self.data | override), encoding="utf-8")
                with self.subTest(override=override), self.assertRaises(ValueError):
                    check()
            for override in ({"source": "../out.pyx"}, {"output": "../out.pyd"}, {"source_sha256": ""},
                             {"status": "failed"}, {"bytes": 123456}, {"sha256": "f"*64}):
                self.report.write_text(json.dumps(self.data | {"modules": [self.row | override]}),
                                       encoding="utf-8")
                with self.subTest(override=override), self.assertRaises(ValueError):
                    check()
            self.write()
            self.bin.write_bytes(b"x" * self.row["bytes"])
            with self.assertRaises(ValueError):
                check()
            self.bin.with_name("extra.pyd").write_bytes(b"unreported")
            with self.assertRaisesRegex(ValueError, "stale"):
                check()

    def test_refuse_incremental_or_unreviewed(self):
        output = self.root / "extensions.7z"
        with patch.object(overlay.extensions, "LOCK", self.lock):
            self.lock.write_text('{"modules":{"sage.missing":{}}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "omits"):
                overlay.pack(self.root, self.report, output, None)
            self.marker.write_text('{"scope":"incremental"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "completed"):
                overlay.pack(self.root, self.report, output, None)
        self.assertFalse(output.exists())

    def test_archive_listing_rejects_extra_entries_and_links(self):
        entry = "Path = LICENSE\nSize = 4\nEncrypted = -\nAttributes = A"
        with patch.object(overlay.subprocess, "check_output", return_value=entry) as command:
            overlay.members("7z", "test", {"LICENSE"})
            for listing in (entry + "\n\n" + entry, entry.replace("LICENSE", "../LICENSE"),
                            entry + "\nSymbolic Link = dest", entry.replace(" = A", " = D"),
                            entry.replace("Encrypted = -", "Encrypted = +"),
                            entry.replace("Size = 4", "Size = 0"), entry + "\nPath = copy"):
                command.return_value = listing
                with self.subTest(listing=listing), self.assertRaises(ValueError):
                    overlay.members("7z", "test", {"LICENSE"})

    def test_7z_round_trip(self):
        try:
            exe = overlay.archiver()
        except (FileNotFoundError, ImportError):
            self.skipTest("7-Zip not installed")
        archive = self.root / "extensions.7z"
        # Exercise file selection with unrelated files present in the runtime.
        (self.root / "dependency.dll").write_bytes(b"never redistribute")
        with patch.object(overlay, "ROOT", self.fixture), patch.object(overlay.extensions, "LOCK", self.lock), \
                patch.object(overlay.extensions, "check_runtime", self.fake_pe):
            overlay.pack(self.root, self.report, archive, exe)
            stage = self.root / "expanded"
            overlay.unpack(exe, archive, stage, {self.path, overlay.REPORT, *overlay.NOTICES})
            self.assertEqual(overlay.sha(stage / self.path), overlay.sha(self.bin))
            self.assertFalse((stage / "dependency.dll").exists())
            with self.assertRaises(ValueError):
                overlay.pack(self.root, self.report, archive, exe)
            (self.fixture / "LICENSE").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "notice"):
                overlay.unpack(exe, archive, self.root / "again", {self.path, overlay.REPORT, *overlay.NOTICES})

    def test_release_script_uses_embedded_version_and_hashes(self):
        script = (overlay.ROOT / "Install-SageMath.ps1").read_text(encoding="ascii")
        for key in ("@VERSION@", "@REPOSITORY@", "@SOURCE_SHA256@", "@EXTENSIONS_SHA256@"):
            self.assertEqual(script.count(key), 1)
        self.assertIn("v$Version-win64-extensions", script)
        self.assertIn("pip install --require-hashes", script)
        self.assertIn("--overlay $Overlay", script)


if __name__ == "__main__":
    unittest.main()
