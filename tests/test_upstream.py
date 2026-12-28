"""Offline tests for upstream selection and read-only publication checks."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci import upstream


COMMIT = "a" * 40
NEXT = "b" * 40
BASE = dict(version="11.0", commit=COMMIT, upstream=upstream.UPSTREAM, max_minor_step=1)
LISTING = f"""\
{NEXT}\trefs/tags/11.1^{{}}
{NEXT}\trefs/tags/12.0.rc0
{COMMIT}\trefs/tags/11.0
{COMMIT}\trefs/tags/11.1
{NEXT}\trefs/tags/11.2.beta1
{NEXT}\trefs/tags/v12.0
"""


def http_error(code, headers=None):
    return urllib.error.HTTPError("https://api.github.com", code, "error", headers or {}, None)


def response(value, status=200):
    stream = io.BytesIO(json.dumps(value).encode())
    stream.status = status
    return stream


def existing(source=False):
    suffix = "windows-source" if source else "win64-extensions"
    return dict(tag_name=f"v11.1-{suffix}", draft=False, prerelease=source,
                body=f"Description\r\n\r\nUpstream commit `{NEXT}`\r\n\r\nWindows port commit `{COMMIT}`")


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.output = root / "output"
        self.summary = root / "summary"
        baseline = root / "baseline.json"
        baseline.write_text(json.dumps(BASE), encoding="utf-8")
        self.enterContext(patch.object(upstream, "BASELINE", baseline))
        self.enterContext(patch.dict(os.environ, dict(
            GITHUB_REPOSITORY="owner/project", GH_TOKEN="test-only-token",
            GITHUB_OUTPUT=str(self.output), GITHUB_STEP_SUMMARY=str(self.summary))))
        self.git = self.enterContext(patch.object(upstream.subprocess, "run"))
        self.git.return_value.stdout = LISTING.encode()
        self.http = self.enterContext(patch.object(upstream.urllib.request, "build_opener")).return_value.open
        self.sleep = self.enterContext(patch.object(upstream.time, "sleep"))

    def run_cli(self, *args, failure=False):
        self.output.unlink(missing_ok=True)
        self.summary.unlink(missing_ok=True)
        with redirect_stdout(io.StringIO()) as log, redirect_stderr(io.StringIO()) as err:
            code = upstream.main(args)
        self.assertNotIn("test-only-token", log.getvalue() + err.getvalue())
        if failure:
            self.assertNotEqual(code, 0)
            self.assertFalse(self.output.exists())
            self.assertIn("::error title=", err.getvalue())
            return err.getvalue()
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(log.getvalue().strip(), self.summary.read_text(encoding="utf-8").strip())
        lines = self.output.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        return dict(line.split("=", 1) for line in lines)

    def test_parse_tags_and_numeric_order(self):
        tags = upstream.parse_tags(LISTING)
        self.assertEqual(tags, {"11.0": COMMIT, "11.1": NEXT})
        tags.update({"11.9": COMMIT, "11.10.2": COMMIT, "11.10.11": NEXT})
        self.assertEqual(upstream.select(BASE | {"max_minor_step": 10}, tags, "auto", ""),
                         ("11.10.11", NEXT))
        for invalid in ("", "invalid", LISTING + LISTING, f"{NEXT}\trefs/tags/11.0^{{}}"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                upstream.parse_tags(invalid)

    def test_defaults_and_explicit_check_build(self):
        self.assertEqual(self.run_cli("--mode", "check", "--version", ""),
                         dict(version="11.0", commit=COMMIT, run="true"))
        self.assertEqual(self.run_cli("--mode", "build"),
                         dict(version="11.1", commit=NEXT, run="true"))
        self.assertEqual(self.run_cli("--mode", "build", "--version", "11.0")["commit"], COMMIT)
        self.assertEqual(self.run_cli("--mode", "check", "--version", "11.1")["commit"], NEXT)
        self.http.assert_not_called()
        self.assertEqual(self.git.call_args.args[0], ["git", "ls-remote", "--tags", BASE["upstream"]])
        self.assertNotIn("GH_TOKEN", self.git.call_args.kwargs["env"])

    def test_manual_values_are_strict(self):
        for bad in ("v11.1", "11.1 \n", "11.1.rc0", "11", "11.1.2.3", "11.１", "refs/tags/11.1"):
            with self.subTest(bad=bad):
                self.run_cli("--mode", "publish", "--version", bad, failure=True)
        self.git.assert_not_called()
        self.run_cli("--mode", "publish", "--version", "11.0.1", failure=True)
        self.http.assert_not_called()

    def test_no_downgrade_rewritten_tag_or_skipped_release_range(self):
        cases = (
            (LISTING + f"{NEXT}\trefs/tags/10.10\n", "10.10"),
            (LISTING.replace(COMMIT, NEXT), "11.1"),
            (LISTING.replace("refs/tags/11.0", "refs/tags/10.0"), "11.1"),
            (LISTING + f"{NEXT}\trefs/tags/12.0\n", ""),
            (LISTING + f"{NEXT}\trefs/tags/11.2\n", ""),
        )
        for listing, requested in cases:
            with self.subTest(requested=requested):
                self.git.return_value.stdout = listing.encode()
                self.run_cli("--mode", "auto", "--version", requested, failure=True)
        self.http.assert_not_called()

    def test_existing_release_and_missing_release(self):
        for mode in ("auto", "publish", "source"):
            with self.subTest(mode=mode):
                release = existing(source=mode == "source")
                self.http.side_effect = [http_error(404), response(release)]
                self.assertEqual(self.run_cli("--mode", mode)["run"], "true")
                self.assertEqual(self.run_cli("--mode", mode)["run"], "false")
                request = self.http.call_args.args[0]
                self.assertEqual(request.full_url, "https://api.github.com/repos/owner/project/"
                                 "releases/tags/" + release["tag_name"])
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(request.get_header("Authorization"), "Bearer test-only-token")

    def test_conflicts_or_malformed_responses_fail(self):
        release = existing()
        for bad in (None, [], {}, release | {"draft": True}, release | {"tag_name": "other"},
                    release | {"prerelease": True}, release | {"body": None},
                    release | {"body": f"Windows port commit `{NEXT}`"},
                    release | {"body": f"Upstream commit `{COMMIT}`"},
                    release | {"body": release["body"] + f"\nUpstream commit `{NEXT}`"}):
            with self.subTest(bad=bad):
                self.http.return_value = response(bad)
                self.run_cli("--mode", "auto", failure=True)
        self.http.return_value = response(None, status=204)
        self.run_cli("--mode", "source", failure=True)

    def test_api_errors_never_mean_missing(self):
        for code in (301, 401, 403, 422, 429, 500, 503):
            with self.subTest(code=code):
                self.http.side_effect = http_error(code)
                self.assertIn(f"HTTP {code}", self.run_cli("--mode", "auto", failure=True))
        self.http.side_effect = OSError("offline")
        self.run_cli("--mode", "auto", failure=True)
        self.http.reset_mock()
        for env in (dict(GH_TOKEN=""), dict(GITHUB_REPOSITORY="../other"), dict(GITHUB_REPOSITORY="")):
            with patch.dict(os.environ, env):
                self.run_cli("--mode", "auto", failure=True)
        self.http.assert_not_called()

    def test_network_retries_and_git_exhaustion(self):
        self.git.side_effect = [subprocess.TimeoutExpired("git", 1),
                                subprocess.CalledProcessError(1, "git"), Mock(stdout=LISTING.encode())]
        self.http.side_effect = [http_error(503), http_error(429, {"Retry-After": "6"}),
                                 TimeoutError(), response(existing())]
        self.assertEqual(self.run_cli("--mode", "publish")["run"], "false")
        self.sleep.assert_any_call(6)
        self.assertEqual(self.git.call_count, 3)
        self.assertEqual(self.http.call_count, 4)
        self.git.side_effect = subprocess.CalledProcessError(1, "git")
        self.run_cli("--mode", "check", failure=True)


if __name__ == "__main__":
    unittest.main()
