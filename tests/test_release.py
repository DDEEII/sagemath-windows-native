"""Offline coverage of the GitHub release path, including ambiguous responses."""

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci import release


PORT = "a" * 40
UPSTREAM = "b" * 40
RUNTIME = "SageMath-11.0-win64.7z"
OVERLAY = "SageMath-11.0-win64-extensions.7z"
INSTALLER = "Install-SageMath.ps1"
TAG = "v11.0-win64"
REPO = "testing/windows"
ENV = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": REPO,
       "GITHUB_SHA": PORT, "GITHUB_SERVER_URL": "https://github.com",
       "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch",
       "GH_TOKEN": "test-only"}


class FakeGitHub:
    """Accept only the repository requests used by release.py. No sockets."""

    def __init__(self):
        self.draft = None
        self.ref = None
        self.assets = {}
        self.writes = []
        self.disconnect = None
        self.status = 200
        self.alter = None
        self.extra = []
        self.fail_upload = False
        self.head = PORT
        self.advance_after = None

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        prefix = f"/repos/{REPO}"
        assert url.scheme == "https" and url.path.startswith(prefix)
        assert request.get_header("Authorization") == "Bearer test-only"
        assert request.get_header("X-github-api-version")
        path = url.path[len(prefix):]
        method = request.get_method()
        query = parse_qs(url.query)
        upload = path == "/releases/42/assets" and method == "POST"
        assert url.hostname == ("uploads.github.com" if upload else "api.github.com")

        def error(status):
            return urllib.error.HTTPError(request.full_url, status, "API error", {}, None)

        if self.status != 200:
            raise error(self.status)
        if method != "GET":
            self.writes.append((method, path))
        if path == "":
            result = {"default_branch": "main", "full_name": REPO}
        elif path == "/git/ref/heads/main" and method == "GET":
            result = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.head}}
        elif path.startswith("/git/ref/tags/"):
            if self.ref is None:
                raise error(404)
            result = self.ref
        elif path == "/git/refs" and method == "POST":
            assert self.ref is None
            payload = json.loads(request.data)
            self.ref = {"ref": payload["ref"], "object": {"type": "commit", "sha": payload["sha"]}}
            result = self.ref
        elif path == "/releases" and method == "POST":
            assert self.draft is None
            self.draft = dict(id=42, **json.loads(request.data))
            assert self.draft["draft"] is True
            result = self.draft
        elif path == "/releases/42" and method == "PATCH":
            assert self.draft["draft"] is True and self.ref is not None
            assert json.loads(request.data) == {"draft": False}
            self.draft["draft"] = False
            result = self.draft
        elif path == "/releases/42" and method == "GET":
            result = self.draft
        elif path == "/releases/assets/99":
            name = next(key for key, value in self.assets.items() if value.get("id") == 99)
            result = self.assets[name]
            if method == "DELETE":
                assert self.draft["draft"] and result["state"] == "starter" and result["size"] == 0
                del self.assets[name]
                response = io.BytesIO()
                response.status = 204
                return response
        elif upload:
            assert self.draft["draft"] is True
            name = query["name"][0]
            assert name not in self.assets
            if self.fail_upload:
                self.fail_upload = False
                self.assets[name] = {"name": name, "id": 99, "state": "starter", "size": 0}
                raise error(502)
            payload = request.data.read()
            assert int(request.get_header("Content-length")) == len(payload)
            entry = {"name": name, "size": len(payload), "state": "uploaded",
                     "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
            if self.alter:
                self.alter(entry)
            self.assets[name] = result = entry
        elif method == "GET" and path in ("/releases", "/releases/42/assets"):
            rows = self.extra + ([self.draft] if self.draft else [])
            if path.endswith("/assets"):
                rows = list(self.assets.values())
            page = int(query["page"][0])
            assert query["per_page"] == ["100"]
            result = rows[(page - 1) * 100:page * 100]
        else:
            raise AssertionError(f"Unexpected operation {method} {path}")
        if self.advance_after == (method, path):
            self.head = "c" * 40
        if self.disconnect == (method, path):
            self.disconnect = None
            raise TimeoutError("Server applied change, response lost")
        return io.BytesIO(json.dumps(result).encode())


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGitHub()
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.enterContext(patch("urllib.request.build_opener", return_value=self.api))
        self.sleep = self.enterContext(patch("time.sleep"))
        self.enterContext(patch("sys.stdout", new=io.StringIO()))
        self.enterContext(patch("sys.stderr", new=io.StringIO()))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.args = ["--assets", str(self.root), "--version", "11.0", "--commit", UPSTREAM]
        self.metadata = {"version": "11.0", "upstream_commit": UPSTREAM, "port_commit": PORT}
        for name in (RUNTIME, "SageMath-11.0-windows-source.7z",
                     "SageMath-11.0-windows.patch", "build-reports.zip"):
            (self.root / name).write_bytes(name.encode())
        self.sums()

    def sums(self):
        (self.root / "provenance.json").write_text(json.dumps(self.metadata), encoding="utf-8")
        lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                 for p in self.root.iterdir() if p.name != release.CHECKSUMS]
        (self.root / release.CHECKSUMS).write_text("".join(lines), encoding="ascii")

    def run_cli(self, *extra):
        release.main(self.args + list(extra))

    def test_offline_without_token(self):
        with patch.dict(os.environ, {}, clear=True), patch("urllib.request.build_opener") as opener:
            self.run_cli("--check-only")
            opener.assert_not_called()
            with self.assertRaises(release.ReleaseError):
                self.run_cli()

    def test_source_preview_is_separate(self):
        with self.assertRaises(release.ReleaseError):
            self.run_cli("--source-only")
        (self.root / RUNTIME).unlink()
        self.sums()
        with self.assertRaises(release.ReleaseError):
            self.run_cli()
        self.run_cli("--check-only", "--source-only")
        self.run_cli("--source-only")
        self.assertTrue(self.api.draft["prerelease"])
        self.assertEqual(self.api.draft["tag_name"], "v11.0-windows-source")
        self.assertIn("source preview", self.api.draft["name"])
        self.assertNotIn(RUNTIME, self.api.assets)

    def test_extension_release_is_distinct(self):
        (self.root / RUNTIME).rename(self.root / OVERLAY)
        (self.root / INSTALLER).write_bytes(b"test installer")
        self.sums()
        with patch.dict(os.environ, {}, clear=True):
            self.run_cli("--overlay", "--check-only")
        self.assertFalse(self.api.writes)
        self.run_cli("--overlay")
        self.assertEqual(self.api.draft["tag_name"], "v11.0-win64-extensions")
        self.assertFalse(self.api.draft["prerelease"])
        self.assertFalse(self.api.draft["draft"])
        self.assertEqual(len(self.api.assets), 7)
        self.assertIn(OVERLAY, self.api.assets)
        self.assertIn(INSTALLER, self.api.assets)
        self.assertNotIn(RUNTIME, self.api.assets)
        self.assertIn("extensions only", self.api.draft["name"])
        self.assertIn("在本机编译外部组件", self.api.draft["name"])
        self.assertIn("cannot run on its own", self.api.draft["body"])
        self.assertIn("需要下载依赖并在本机编译外部组件", self.api.draft["body"])
        self.api.writes.clear()
        self.run_cli("--overlay")
        self.assertFalse(self.api.writes)

    def test_extension_assets_are_strict(self):
        with self.assertRaises(SystemExit):
            self.run_cli("--overlay", "--source-only")
        (self.root / RUNTIME).unlink()
        for files in ([OVERLAY], [INSTALLER], [OVERLAY, INSTALLER, RUNTIME],
                      [OVERLAY, INSTALLER, "sources-lib.7z"], [OVERLAY, INSTALLER, "libprebuilt.dll"]):
            for name in files:
                (self.root / name).write_bytes(b"test")
            self.sums()
            with self.subTest(files=files), self.assertRaises(release.ReleaseError):
                self.run_cli("--overlay")
            for name in files:
                (self.root / name).unlink()
        self.assertFalse(self.api.writes)

    def test_stale_build_never_writes(self):
        self.api.head = "c" * 40
        with self.assertRaisesRegex(release.ReleaseError, "HEAD"):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_branch_change_during_upload_or_before_publish(self):
        for write in [("POST", "/releases/42/assets"), ("POST", "/git/refs")]:
            with self.subTest(write=write):
                self.api.__init__()
                self.api.advance_after = write
                with self.assertRaisesRegex(release.ReleaseError, "HEAD"):
                    self.run_cli()
                self.assertEqual(self.api.writes[-1], write)
                self.assertEqual(self.api.writes.count(write), 1)
                self.assertTrue(self.api.draft["draft"])

    def test_invalid_artifacts(self):
        for name in ("build-reports.zip", "SageMath-11.0-windows.patch", "SageMath-11.0-windows-source.7z"):
            with self.subTest(name=name):
                f = self.root / name
                content = f.read_bytes()
                f.unlink()
                self.sums()
                with self.assertRaises(release.ReleaseError):
                    self.run_cli()
                f.write_bytes(content)
        for name in ("secrets.env", "sources-.7z", "sources-pkg.7z.002", RUNTIME + ".001"):
            f = self.root / name
            f.write_bytes(b"unexpected")
            self.sums()
            with self.assertRaises(release.ReleaseError):
                self.run_cli()
            f.unlink()
        self.sums()
        with patch.object(release, "LIMIT", (self.root / release.CHECKSUMS).stat().st_size):
            with self.assertRaisesRegex(release.ReleaseError, "2 GiB"):
                self.run_cli()
        (self.root / RUNTIME).write_bytes(b"")
        self.sums()
        with self.assertRaisesRegex(release.ReleaseError, "nonempty"):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_missing_duplicate_or_mismatched_hash(self):
        path = self.root / release.CHECKSUMS
        lines = path.read_text().splitlines(keepends=True)
        for entries in (lines[:-1], lines + lines[:1], ["bogus\n"], lines + ["a" * 64 + "  ../fake"]):
            path.write_text("".join(entries))
            with self.assertRaises(release.ReleaseError):
                self.run_cli()
        self.sums()
        (self.root / RUNTIME).write_bytes(b"changed")
        with self.assertRaisesRegex(release.ReleaseError, "SHA-256 mismatch"):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_provenance_must_match(self):
        for field in self.metadata:
            with patch.dict(self.metadata, {field: "f" * 40}):
                self.sums()
                with self.assertRaisesRegex(release.ReleaseError, "provenance"):
                    self.run_cli()
        self.assertFalse(self.api.writes)

    def test_trust_boundary(self):
        for field, value in [("GITHUB_REF", "refs/heads/untrusted"), ("GITHUB_EVENT_NAME", "pull_request_target"),
                             ("GITHUB_ACTIONS", "false"), ("GH_TOKEN", ""), ("GITHUB_SHA", "0" * 40)]:
            with patch.dict(os.environ, {field: value}), self.assertRaises(release.ReleaseError):
                self.run_cli()
        self.assertFalse(self.api.writes)

    def test_split_volumes_and_pagination(self):
        (self.root / RUNTIME).unlink()
        for name in [RUNTIME + ".001", RUNTIME + ".002", "sources-one.7z"] + [
                f"sources-many.7z.{i:03}" for i in range(1, 101)]:
            (self.root / name).write_bytes(b"volume")
        self.sums()
        self.api.extra = [{"tag_name": f"v{i}"} for i in range(100)]
        self.run_cli()
        self.assertEqual(self.api.draft["target_commitish"], PORT)
        self.assertEqual(self.api.draft["tag_name"], TAG)
        self.assertFalse(self.api.draft["draft"])
        self.assertFalse(self.api.draft["prerelease"])
        self.assertEqual(set(self.api.assets), {p.name for p in self.root.iterdir()})
        self.assertEqual(self.api.writes[-1], ("PATCH", "/releases/42"))
        self.api.writes.clear()
        self.run_cli()
        self.assertFalse(self.api.writes)

    def test_interrupted_write_is_reconciled_before_retry(self):
        for write in [("POST", "/releases"), ("POST", "/releases/42/assets"),
                      ("POST", "/git/refs"), ("PATCH", "/releases/42")]:
            with self.subTest(write=write):
                self.api.__init__()
                self.api.disconnect = write
                self.run_cli()
                self.assertFalse(self.api.draft["draft"])
                self.assertEqual(len(self.api.writes), 3 + len(self.api.assets))
        self.assertEqual(self.sleep.call_count, 4)

    def test_conflicting_or_incomplete_remote_asset_stays_draft(self):
        for change in ({"size": 0}, {"state": "starter"}, {"name": "unexpected"},
                       {"digest": None}, {"digest": "sha256:" + "f" * 64}):
            with self.subTest(change=change):
                self.api.__init__()
                self.api.alter = lambda entry: entry.update(change)
                with self.assertRaises(release.ReleaseError):
                    self.run_cli()
                self.assertTrue(self.api.draft["draft"])
                self.assertIsNone(self.api.ref)
                self.assertNotIn(("PATCH", "/releases/42"), self.api.writes)

    def test_gateway_failure_leaves_an_empty_placeholder(self):
        self.api.fail_upload = True
        self.run_cli()
        self.assertEqual(self.api.writes.count(("DELETE", "/releases/assets/99")), 1)
        self.assertEqual(self.sleep.call_count, 1)
        self.assertFalse(self.api.draft["draft"])
        self.assertTrue(all(a["state"] == "uploaded" for a in self.api.assets.values()))

    def test_public_release_never_deletes_even_an_empty_placeholder(self):
        self.run_cli()
        self.api.writes.clear()
        self.api.assets[RUNTIME] = {"name": RUNTIME, "id": 99, "state": "starter", "size": 0}
        with self.assertRaises(release.ReleaseError):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_public_release_never_modified(self):
        self.run_cli()
        self.api.writes.clear()
        for obj, change in [(self.api.draft, {"target_commitish": UPSTREAM}),
                            (self.api.ref["object"], {"sha": UPSTREAM}),
                            (self.api.assets[RUNTIME], {"size": 10000})]:
            with patch.dict(obj, change), self.assertRaises(release.ReleaseError):
                self.run_cli()
        del self.api.assets[RUNTIME]
        with self.assertRaises(release.ReleaseError):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_conflicting_draft(self):
        self.run_cli()
        self.api.writes.clear()
        self.api.draft.update(draft=True, body="unrelated")
        with self.assertRaisesRegex(release.ReleaseError, "different build"):
            self.run_cli()
        self.assertFalse(self.api.writes)

    def test_failed_listing_never_creates_draft(self):
        self.api.status = 502
        with self.assertRaises(release.Retryable):
            self.run_cli()
        self.assertEqual(self.sleep.call_count, 4)
        for code in (401, 403, 404, 409, 422):
            self.api.status = code
            with self.assertRaises(release.ReleaseError):
                self.run_cli()
        self.assertFalse(self.api.writes)


if __name__ == "__main__":
    unittest.main()
