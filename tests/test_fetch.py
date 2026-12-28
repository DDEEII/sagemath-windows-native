"""Offline verification of Windows cache handling and UCRT64 extraction."""
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))
import fetch  # noqa: E402


class Reply(io.BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}


class CacheTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.blob = b"archive body"
        self.item = {
            "path": "nested/file.tar.gz", "url": fetch.MSYS + "file.tar.gz",
            "bytes": len(self.blob), "sha256": hashlib.sha256(self.blob).hexdigest(),
        }
        self.path = self.base / self.item["path"]
        self.path.parent.mkdir()
        self.part = self.path.with_name(self.path.name + ".part")
        self.opener = Mock()

    def run_fetch(self, **kwargs):
        return fetch.ensure(self.base, self.item, opener=self.opener, **kwargs)

    def test_real_lock_agreement(self):
        items, repo = fetch.load_locks(ROOT)
        base, _ = fetch.load_locks(ROOT, include_headers=False)
        self.assertEqual(len(base), 178)
        self.assertEqual(len(items), 195)
        self.assertEqual(items[:len(base)], base)
        self.assertTrue(all(i["path"].startswith("fullcc/full-deps/cache/") for i in items[len(base):]))
        self.assertEqual(repo["url"], fetch.SINGULAR)
        for item in items:
            for url in fetch.sources(item["url"]):
                self.assertTrue(fetch.trusted(url))
        self.assertIn("/OLD/2.17/", fetch.sources(fetch.PARI + "unix/pari-2.17.1.tar.gz")[0])

    def test_require_matching_development_archive(self):
        with self.assertRaisesRegex(ValueError, "Development archive lock mismatch"):
            fetch.add_headers([])

    def test_correct_cache_never_downloads(self):
        self.path.write_bytes(self.blob)
        self.assertFalse(self.run_fetch())
        self.assertFalse(self.run_fetch(offline=True))
        self.opener.open.assert_not_called()

    def test_offline_missing_or_bad(self):
        with self.assertRaises(RuntimeError):
            self.run_fetch(offline=True)
        self.path.write_bytes(b"x" * len(self.blob))
        with self.assertRaises(RuntimeError):
            self.run_fetch(offline=True)
        self.opener.open.assert_not_called()

    @patch("fetch.time.sleep")
    def test_retry_hash_failure_and_mirror(self, sleep):
        self.path.write_bytes(b"old")
        self.opener.open.side_effect = [Reply(b"x" * len(self.blob)), Reply(self.blob)]
        self.assertTrue(self.run_fetch())
        self.assertEqual(self.path.read_bytes(), self.blob)
        self.assertFalse(self.part.exists())
        urls = [call.args[0].full_url for call in self.opener.open.call_args_list]
        self.assertIn("repo.msys2.org", urls[0])
        self.assertIn("mirror.msys2.org", urls[1])
        sleep.assert_called_once()

    def test_never_publish_bad_data(self):
        self.path.write_bytes(b"previous")
        self.opener.open.return_value = Reply(b"x" * len(self.blob))
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            self.run_fetch(attempts=1)
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertFalse(self.part.exists())

    @patch("fetch.time.sleep")
    def test_resume_interrupted_body(self, sleep):
        size = len(self.blob)
        self.opener.open.side_effect = [
            Reply(self.blob[:3]),
            Reply(self.blob[3:], 206, {"Content-Range": f"bytes 3-{size-1}/{size}"}),
        ]
        self.assertTrue(self.run_fetch())
        self.assertEqual(self.opener.open.call_args.args[0].get_header("Range"), "bytes=3-")
        self.assertEqual(self.path.read_bytes(), self.blob)

    def test_resume_when_server_ignores_range(self):
        self.part.write_bytes(b"old")
        self.opener.open.return_value = Reply(self.blob)
        self.assertTrue(self.run_fetch())
        self.assertEqual(self.path.read_bytes(), self.blob)

    def test_incorrect_content_range(self):
        self.part.write_bytes(b"abc")
        self.opener.open.return_value = Reply(self.blob, 206, {"Content-Range": "bytes 0-9/10"})
        with self.assertRaisesRegex(RuntimeError, "Content-Range"):
            self.run_fetch(attempts=1)
        self.assertFalse(self.part.exists())
        self.assertFalse(self.path.exists())

    def test_hard_linked_partial_is_never_overwritten(self):
        self.path.write_bytes(b"safe")
        self.part.hardlink_to(self.path)
        with self.assertRaisesRegex(RuntimeError, "Unsafe partial"):
            self.run_fetch(attempts=1)
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.opener.open.assert_not_called()

    def test_reject_sources_and_downgrade(self):
        for url in ("http://github.com/repo", "https://github.com.example.com/file",
                    "file:///C:/archive", "https://example.com@github.com/repo"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetch.trusted(url)
        with self.assertRaises(ValueError):
            fetch.HTTPSOnly().redirect_request(None, None, 302, None, {}, "http://github.com/")

    def test_reject_relative_windows_tricks(self):
        for name in ("../fixture", "/tmp/file", "C:/path", "A/../file", "a\\b", ".",
                     "a/b:stream", "a//b", "a/CON", "Lpt1.log", "x/COM9", "x/aux .txt",
                     "x/NUL", "a/dir.", "a/dir ", "a/./b", "\\\\server\\file"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                fetch.parts(name)

    def test_link_component_rejected(self):
        outside = self.base / "other"
        outside.mkdir()
        try:
            (self.base / "alias").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is unavailable on this host")
        with self.assertRaises(ValueError):
            fetch.under(self.base, "alias/target")

    def extract(self, members):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for name, kind, body in members:
                member = tarfile.TarInfo(name)
                member.type = kind
                if kind == tarfile.REGTYPE:
                    member.size = len(body)
                    tar.addfile(member, io.BytesIO(body))
                else:
                    member.linkname = body
                    tar.addfile(member)
        buffer.seek(0)
        with tarfile.open(fileobj=buffer, mode="r|") as tar:
            fetch.extract_package(tar, self.base)

    def test_extract_hardlinks_even_if_forward(self):
        self.extract([
            ("ucrt64/bin/gcc.exe", tarfile.LNKTYPE, "ucrt64/bin/cc.exe"),
            ("ucrt64/bin/cc.exe", tarfile.REGTYPE, b"cc"),
            ("usr/share/unused", tarfile.REGTYPE, b"ignored"),
        ])
        self.assertEqual((self.base / "ucrt64/bin/gcc.exe").read_bytes(), b"cc")
        self.assertFalse((self.base / "usr").exists())

    def test_reject_unsafe_tar_names_and_links(self):
        for member in [
            ("ucrt64/../escape", tarfile.REGTYPE, b"escape"),
            ("ucrt64/target", tarfile.SYMTYPE, "../other"),
            ("ucrt64/target", tarfile.LNKTYPE, "other/file"),
            ("ucrt64/target", tarfile.LNKTYPE, "ucrt64/../other"),
            ("ucrt64/target", tarfile.CHRTYPE, ""),
        ]:
            with self.subTest(member=member), self.assertRaises(ValueError):
                self.extract([member])
        self.assertFalse((self.base / "escape").exists())

    def test_reject_existing_link_in_staging(self):
        outside = self.base / "other"
        outside.mkdir()
        try:
            (self.base / "ucrt64").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is unavailable on this host")
        with self.assertRaises(ValueError):
            self.extract([("ucrt64/target", tarfile.REGTYPE, b"escape")])
        self.assertFalse((outside / "target").exists())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_local_sparse_and_full_checkout(self):
        source = self.base / "source"
        source.mkdir()
        for folder in (*fetch.SOURCE_DIRS, *fetch.OMITTED, "Tst"):
            (source / folder).mkdir()
            (source / folder / "test.cc").write_bytes(b"test")
        (source / "COPYING").write_bytes(b"license")
        git = ["git", "-C", source]
        for args in (["init", "-q"], ["config", "uploadpack.allowFilter", "true"],
                     ["add", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                      "-c", "commit.gpgSign=false", "commit", "-qm", "test"],
                     ["-c", "tag.gpgSign=false", "tag", "Release-4-4-1"]):
            subprocess.run(git + args, check=True)
        commit = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        spec = {"url": source.as_uri(), "commit": commit, "path": "ginac/Singular", "tag": "Release-4-4-1"}
        dest = self.base / spec["path"]
        fetch.checkout(self.base, spec, attempts=1)
        fetch.checkout(self.base, spec, offline=True)
        for folder in (*fetch.OMITTED, "Tst"):
            self.assertFalse((dest / folder).exists())
        subprocess.run(["git", "-C", dest, "sparse-checkout", "set", "--cone", "kernel"], check=True)
        with self.assertRaisesRegex(ValueError, "Incomplete Singular"):
            fetch.checkout(self.base, spec, offline=True)
        full = self.base / "full"
        fetch.clone(full, spec, sparse=False)
        self.assertTrue((full / "Tst/test.cc").exists())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_git_checkout_verified_offline(self):
        git = ["git", "-C", self.base]
        subprocess.run(git + ["init", "-q"], check=True)
        f = self.base / "a"
        f.write_bytes(b"x")
        subprocess.run(git + ["add", "a"], check=True)
        subprocess.run(git + ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                               "-c", "commit.gpgSign=false", "commit", "-qm", "test"], check=True)
        commit = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        fetch.verify_checkout(self.base, commit)
        with self.assertRaises(ValueError):
            fetch.verify_checkout(self.base, "0" * 40)
        f.write_bytes(b"local change")
        with self.assertRaises(ValueError):
            fetch.verify_checkout(self.base, commit)
        self.assertEqual(f.read_bytes(), b"local change")


if __name__ == "__main__":
    unittest.main()
