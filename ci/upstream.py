"""Select and pin a stable Sage tag for the Windows build.

Check defaults to the reviewed baseline. The other modes default to the
newest stable release. Source, publish and auto also check for an existing
GitHub release. This step is read-only and needs no publication permission.
"""

import argparse
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request


BASELINE = Path(__file__).with_name("baseline.json")
UPSTREAM = "https://github.com/sagemath/sage.git"
MODES = ("check", "source", "build", "publish", "auto")
VERSION = re.compile(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?")
SHA = re.compile(r"[0-9a-f]{40}")
ATTEMPTS = 4


def version_key(version):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("Expected a stable version such as 11.0 or 11.0.1")
    return tuple(map(int, version.split(".")))


def parse_tags(output):
    """Resolve annotated tags to commits, regardless of line order."""
    direct, peeled = {}, {}
    for line in output.splitlines():
        sha, sep, ref = line.partition("\trefs/tags/")
        if not sep or not SHA.fullmatch(sha):
            raise ValueError("Malformed git ls-remote output")
        version = ref.removesuffix("^{}")
        if not VERSION.fullmatch(version):
            continue
        group = direct if version == ref else peeled
        if version in group:
            raise ValueError(f"Duplicate upstream ref for {version}")
        group[version] = sha
    if not direct or peeled.keys() - direct.keys():
        raise ValueError("Incomplete upstream tag listing")
    return direct | peeled


def read_tags():
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    env.pop("GH_TOKEN", None)
    for attempt in range(ATTEMPTS):
        try:
            result = subprocess.run(["git", "ls-remote", "--tags", UPSTREAM],
                                    env=env, check=True, capture_output=True, timeout=90)
            return parse_tags(result.stdout.decode("utf-8", "replace"))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            if attempt + 1 == ATTEMPTS:
                raise ValueError("Could not list Sage tags after retries") from exc
            print("Retrying git ls-remote", file=sys.stderr)
            time.sleep(2 ** attempt)


def select(baseline, tags, mode, requested):
    version, commit = baseline["version"], baseline["commit"]
    step = baseline["max_minor_step"]
    base = version_key(version)
    if (baseline["upstream"] != UPSTREAM or not SHA.fullmatch(commit)
            or type(step) is not int or step < 0):
        raise ValueError("Invalid Sage baseline")
    if tags.get(version) != commit:
        raise ValueError(f"Reviewed Sage tag {version} is missing or was rewritten")
    chosen = requested or (version if mode == "check" else max(tags, key=version_key))
    key = version_key(chosen)
    if chosen not in tags:
        raise ValueError(f"No stable upstream Sage tag for {chosen}")
    if key < base:
        raise ValueError(f"Refusing downgrade from {version} to {chosen}")
    if key[0] != base[0] or key[1] - base[1] > step:
        raise ValueError(f"Sage {chosen} exceeds the reviewed update range from {version}")
    return chosen, tags[chosen]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def published(tag, commit, *, source):
    """Only a genuine 404 means a new build should run."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN")
    if (not token or not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII)
            or repo.split("/")[1] in {".", ".."}):
        raise ValueError("Release lookup requires GH_TOKEN and GITHUB_REPOSITORY")
    url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2026-03-10",
    })
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(ATTEMPTS):
        delay = 2 ** attempt
        try:
            with opener.open(request, timeout=45) as response:
                if response.status != 200:
                    raise ValueError(f"Unexpected GitHub response HTTP {response.status}")
                release = json.load(response)
            break
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 404:
                return False
            retry = exc.headers.get("Retry-After", "") if exc.headers else ""
            transient = exc.code in (408, 429, 500, 502, 503, 504) or (exc.code == 403 and retry)
            if not transient or attempt + 1 == ATTEMPTS:
                raise ValueError(f"GitHub release lookup returned HTTP {exc.code}") from exc
            if retry:
                if not retry.isdigit() or int(retry) > 120:
                    raise ValueError("GitHub release lookup is rate limited") from exc
                delay = max(delay, int(retry))
        except (http.client.HTTPException, OSError, json.JSONDecodeError) as exc:
            if attempt + 1 == ATTEMPTS:
                raise ValueError("GitHub release lookup failed after retries") from exc
        print(f"Retrying GitHub release lookup in {delay}s", file=sys.stderr)
        time.sleep(delay)
    if (not isinstance(release, dict) or release.get("tag_name") != tag
            or release.get("draft") is not False or release.get("prerelease") is not source
            or not isinstance(release.get("body"), str)):
        raise ValueError(f"Unexpected GitHub release metadata for {tag}")
    lines = [line for line in release["body"].splitlines() if line.startswith("Upstream commit")]
    if lines != [f"Upstream commit `{commit}`"]:
        raise ValueError(f"Published {tag} has missing or conflicting upstream_commit")
    return True


def output(mode, version, commit, run):
    decision = "true" if run else "false"
    summary = f"SageMath {version} ({mode}) at {commit}"
    summary += " will run" if run else " is already published with the same upstream commit"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(summary + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            stream.write(f"version={version}\ncommit={commit}\nrun={decision}\n")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--version", default="", nargs="?", const="")
    try:
        args = parser.parse_args(argv)
        if args.version:
            version_key(args.version)
        baseline = json.loads(BASELINE.read_text(encoding="utf-8-sig"))
        version, commit = select(baseline, read_tags(), args.mode, args.version)
        run = True
        if args.mode in ("source", "publish", "auto"):
            source = args.mode == "source"
            suffix = "windows-source" if source else "win64-extensions"
            run = not published(f"v{version}-{suffix}", commit, source=source)
        output(args.mode, version, commit, run)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        msg = str(exc).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Sage upstream selection failed::{msg}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
