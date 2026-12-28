"""Offline integration tests for the Windows release packager."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci import overlay, package, release, test_runtime


VERSION = "11.0"
SOURCE = "SageMath-11.0-windows-source.7z"
PATCH = "SageMath-11.0-windows.patch"
EXTENSIONS = "SageMath-11.0-win64-extensions.7z"
INSTALLER = "Install-SageMath.ps1"
COMMON = {SOURCE, PATCH, "SHA256SUMS.txt", "provenance.json", "build-reports.zip"}


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) + "\n", encoding="utf-8", newline="\n")


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], stdin=subprocess.DEVNULL, env=os.environ)


def fixture_head(directory):
    """Create the checkout only in the disposable test directory."""
    git(directory, "init", "-q")
    git(directory, "config", "core.autocrlf", "false")
    git(directory, "add", "-A")
    tree = git(directory, "write-tree").decode().strip()
    commit = git(directory, "commit-tree", tree, "-m", "test fixture").decode().strip()
    git(directory, "update-ref", "HEAD", commit)
    return commit


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("git"):
            raise unittest.SkipTest("Git unavailable")
        try:
            cls.exe = overlay.archiver()
        except (FileNotFoundError, ImportError):
            raise unittest.SkipTest("7-Zip unavailable")

    def setUp(self):
        self.enterContext(patch.object(os, "environ", dict(os.environ) | {
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_COUNT": "0",
            "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "GITHUB_REPOSITORY": "test/windows",
        }))
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GITHUB_SHA", "GH_TOKEN", "GITHUB_TOKEN"):
            os.environ.pop(key, None)
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="package test "))).resolve()
        self.root = self.work / "build"
        self.assets = self.work / "assets"
        self.sage = self.root / "sage"
        self.sage.mkdir(parents=True)
        (self.sage / "VERSION.txt").write_bytes(b"11.0\n")
        (self.sage / ".gitattributes").write_bytes(b"source.txt export-ignore\n")
        (self.sage / "source.txt").write_bytes(b"upstream\n")
        upstream = fixture_head(self.sage)
        (self.sage / "source.txt").write_bytes(b"patched\n")
        (self.sage / "new.txt").write_bytes(b"new source\n")
        git(self.sage, "add", "-A")
        self.reports = self.root / "reports"
        self.reports.mkdir()
        self.diff = self.reports / PATCH
        self.diff.write_bytes(git(self.sage, "diff", "--cached", "--binary", "HEAD"))
        self.port = self.work / "port"
        (self.port / "ci").mkdir(parents=True)
        (self.port / "ci/build.py").write_bytes(b"# reviewed builder\n")
        (self.port / "ci/requirements.txt").write_bytes(b"# dependencies\n")
        shutil.copyfile(ROOT / INSTALLER, self.port / INSTALLER)
        specs = []
        self.inputs = []
        for i in range(22):
            name = f"p{i}.tar.gz"
            relative = f"existing/{name}" if i == 0 else f"fullcc/full-deps/cache/{name}"
            path = self.root / "work" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"reviewed source {i}".encode())
            self.inputs.append(path)
            spec = dict(package=f"p{i}", archive=name, bytes=path.stat().st_size, sha256=overlay.sha(path))
            if i == 0:
                spec["existing"] = relative
            specs.append(spec)
        dump(self.port / "ci/headers/sources.json", specs)
        port = fixture_head(self.port)
        os.environ["GITHUB_SHA"] = port
        self.enterContext(patch.object(package, "PORT", self.port))
        self.enterContext(patch.object(overlay, "archiver", return_value=self.exe))
        self.enterContext(patch.object(release, "publish", side_effect=AssertionError("unexpected publication")))
        self.identity = dict(version=VERSION, upstream_commit=upstream, port_commit=port,
                             tree=git(self.sage, "write-tree").decode().strip(), patch_sha256=overlay.sha(self.diff))
        dump(self.reports / "port.json", self.identity)
        self.licenses = dict(header_source_references=22, bundled_static_sources=2, indexed_archives=1,
                             verified_cache_files=1, verified_additional_header_files=17)
        dump(self.reports / "licenses.json", self.licenses)
        for name in ("dependencies.json", "extensions.json", "installed.json", "resolved.json"):
            dump(self.reports / name, dict(status="passed", blockers=[], summary={"modules": 1},
                                           modules=[{"name": "sage.example", "source": "src/sage/example.pyx"}]))
        self.stages = [dict(name=n, status="passed", exit_code=0) for n in test_runtime.STAGES]
        self.summary = dict(status="passed", version=VERSION, total=len(self.stages), passed=len(self.stages),
                            failed=0, pending=0, stages=self.stages)
        dump(self.reports / "tests/summary.json", self.summary)
        self.runtime = self.root / "SageMath-11.0-win64"
        self.runtime.mkdir()
        self.report = self.root / "work/full-build.json"
        dump(self.report, dict(plan_sha256=overlay.sha(self.reports / "extensions.json"),
                               success=True, installed=True, built=1, total=1, failed=0,
                               modules=[{"name": "sage.example", "status": "built"}]))
        (self.reports / "other.json").write_bytes(b"unreviewed")
        (self.reports / "tests/other.log").write_bytes(b"unreviewed")
        (self.port / "other.txt").write_bytes(b"untracked")
        (self.root / "work/other.dll").write_bytes(b"unreviewed")

    def package(self, *flags):
        package.main(["--root", str(self.root), "--assets", str(self.assets), *flags])

    def unpack(self, extra=False):
        self.assertEqual({p.name for p in self.assets.iterdir()}, COMMON | ({EXTENSIONS, INSTALLER} if extra else set()))
        self.assertEqual((self.assets / PATCH).read_bytes(), self.diff.read_bytes())
        release.check_assets(self.assets, VERSION, self.identity["upstream_commit"], self.identity["port_commit"],
                             source_only=not extra, overlay=extra)
        with zipfile.ZipFile(self.assets / "build-reports.zip") as reports:
            names = {"port.json", "extensions.json", "dependencies.json", "licenses.json"}
            if extra:
                names.update({"installed.json", "resolved.json", "tests/summary.json", "full-build.json"})
            self.assertCountEqual(reports.namelist(), names)
            self.assertIsNone(reports.testzip())
        stage = self.work / "unpacked"
        subprocess.run([self.exe, "x", "-t7z", "-bd", "-y", "-o" + str(stage), self.assets / SOURCE],
                       check=True, stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.assertEqual({p.name for p in stage.iterdir()}, {"port", "sage"} | ({"work"} if extra else set()))
        self.assertEqual((stage / "sage/source.txt").read_bytes(), b"patched\n")
        self.assertEqual((stage / "sage/new.txt").read_bytes(), b"new source\n")
        self.assertEqual((stage / "port/ci/build.py").read_bytes(), b"# reviewed builder\n")
        self.assertFalse((stage / "port/other.txt").exists())
        self.assertFalse(list(stage.rglob(".git")))
        return stage

    def test_source_preview_exports_exact_trees(self):
        self.package()
        self.unpack()
        self.assertEqual(git(self.sage, "write-tree").decode().strip(), self.identity["tree"])
        self.assertEqual(git(self.sage, "rev-parse", "HEAD").decode().strip(), self.identity["upstream_commit"])

    def test_overlay_includes_reviewed_inputs_and_pins_both_archives(self):
        def fake_pack(runtime, report, out, exe):
            self.assertEqual(runtime, self.runtime)
            self.assertEqual(report, self.report)
            out.write_bytes(b"verified Sage extensions")

        with patch.object(overlay, "pack", side_effect=fake_pack) as pack, \
                patch.object(package, "check_relocation") as relocated:
            self.package("--overlay")
            relocated.assert_called_once()
            pack.assert_called_once()
        stage = self.unpack(extra=True)
        self.assertCountEqual([overlay.sha(p) for p in (stage / "work").rglob("*") if p.is_file()],
                              [overlay.sha(p) for p in self.inputs])
        installer = (self.assets / INSTALLER).read_text(encoding="utf-8-sig")
        for value in (VERSION, "test/windows", overlay.sha(self.assets / SOURCE), overlay.sha(self.assets / EXTENSIONS)):
            self.assertIn("'" + value + "'", installer)
        self.assertNotRegex(installer, r"@[A-Z_0-9]+@")

    def test_tampered_patch_is_rejected(self):
        self.diff.write_bytes(self.diff.read_bytes() + b"\n")
        with self.assertRaises((ValueError, RuntimeError)):
            self.package()
        self.assertFalse((self.assets / "SHA256SUMS.txt").exists())

    def test_location_dependent_input_blocks_release(self):
        with patch.object(package, "check_relocation", side_effect=ValueError("input mismatch")), \
                patch.object(overlay, "pack") as pack, self.assertRaisesRegex(ValueError, "input mismatch"):
            self.package("--overlay")
        pack.assert_not_called()
        self.assertFalse(self.assets.exists())

    def test_partial_patch_cannot_reconstruct_staged_tree(self):
        self.diff.write_bytes(git(self.sage, "diff", "--cached", "--binary", "HEAD", "--", "source.txt"))
        self.identity["patch_sha256"] = overlay.sha(self.diff)
        dump(self.reports / "port.json", self.identity)
        with self.assertRaisesRegex(ValueError, "tree"):
            self.package()
        self.assertFalse((self.assets / SOURCE).exists())

    def test_changed_development_source_blocks_overlay(self):
        self.inputs[1].write_bytes(b"unreviewed data!!")
        with self.assertRaisesRegex(ValueError, "source size|Source hash"):
            self.package("--overlay")
        self.assertFalse((self.assets / EXTENSIONS).exists())

    def test_missing_header_license_audit_blocks_overlay(self):
        self.licenses["verified_additional_header_files"] = 0
        dump(self.reports / "licenses.json", self.licenses)
        with patch.object(overlay, "pack") as pack, self.assertRaisesRegex(ValueError, "license"):
            self.package("--overlay")
        pack.assert_not_called()
        self.assertFalse((self.assets / EXTENSIONS).exists())

    def test_blocked_plan_is_rejected(self):
        dump(self.reports / "extensions.json", {"status": "blocked", "blockers": ["new dependency"]})
        with self.assertRaises((ValueError, RuntimeError)):
            self.package()
        self.assertFalse((self.assets / SOURCE).exists())

    def test_incomplete_runtime_validation_blocks_overlay(self):
        self.stages[-1]["status"] = "failed"
        dump(self.reports / "tests/summary.json", self.summary)
        with patch.object(overlay, "pack") as pack, self.assertRaises((ValueError, RuntimeError)):
            self.package("--overlay")
        pack.assert_not_called()
        self.assertFalse((self.assets / INSTALLER).exists())


if __name__ == "__main__":
    unittest.main()
