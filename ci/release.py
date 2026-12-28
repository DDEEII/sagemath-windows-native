"""Validate release artifacts locally, or publish from a trusted GitHub Actions job.

Run with --check-only for an entirely offline check. The publishing job must
serialize releases, set GH_TOKEN from github.token, and have contents: write.
No existing tags or uploaded assets are ever replaced.
"""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


LIMIT = 2 * 1024**3
CHECKSUMS = "SHA256SUMS.txt"
SHA = re.compile(r"[0-9a-f]{40}")


class ReleaseError(RuntimeError):
    """The release cannot safely proceed."""


class Retryable(ReleaseError):
    """Read back the server state before deciding whether to repeat a write."""

    def __init__(self, message, delay=0):
        super().__init__(message)
        self.delay = delay


@dataclass(frozen=True)
class Asset:
    path: Path
    size: int
    digest: str


def check_names(names, version, source_only=False, overlay=False):
    base = f"SageMath-{version}"
    required = {CHECKSUMS, "provenance.json", "build-reports.zip",
                f"{base}-windows.patch", f"{base}-windows-source.7z"}
    if overlay:
        if source_only:
            raise ReleaseError("An extension package cannot be a source preview")
        required.update({f"{base}-win64-extensions.7z", "Install-SageMath.ps1"})
    if required - names:
        raise ReleaseError(f"Missing assets: {sorted(required - names)}")
    if source_only or overlay:
        if names != required:
            raise ReleaseError(f"Unexpected assets for this release: {sorted(names - required)}")
        return
    runtime = f"{base}-win64.7z"
    groups = {runtime: []}
    for name in names - required:
        match = re.fullmatch(
            rf"({re.escape(runtime)}|sources-[A-Za-z0-9][A-Za-z0-9_.-]*\.7z)(?:\.([0-9]{{3}}))?",
            name,
        )
        if not match or ".." in name:
            raise ReleaseError(f"Unexpected asset: {name}")
        groups.setdefault(match[1], []).append(match[2] or "")
    for archive, parts in groups.items():
        if not parts:
            raise ReleaseError(f"Missing archive: {archive}")
        if parts != [""] and sorted(parts) != [f"{i:03}" for i in range(1, len(parts) + 1)]:
            raise ReleaseError(f"Mixed or missing volumes: {archive}")


def check_assets(directory, version, commit, port=None, source_only=False, overlay=False):
    """Return the closed set of uploadable files after verifying all local hashes."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", version) or not SHA.fullmatch(commit):
        raise ReleaseError("Expected a stable Sage version and a full upstream commit SHA")
    files = {p.name: p for p in directory.iterdir()}
    if len(files) > 1000 or len({n.casefold() for n in files}) != len(files):
        raise ReleaseError("Too many assets or ambiguous names")
    check_names(set(files), version, source_only, overlay)
    for name, path in files.items():
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < LIMIT:
            raise ReleaseError(f"{name} must be a nonempty regular file smaller than 2 GiB")
    if max(files[n].stat().st_size for n in (CHECKSUMS, "provenance.json")) > 8 * 1024**2:
        raise ReleaseError("Unexpectedly large release metadata")
    metadata = json.loads(files["provenance.json"].read_text(encoding="utf-8-sig"))
    if (not isinstance(metadata, dict) or metadata.get("version") != version or
            metadata.get("upstream_commit") != commit or
            not isinstance(metadata.get("port_commit"), str) or
            not SHA.fullmatch(metadata["port_commit"]) or
            port is not None and metadata["port_commit"] != port):
        raise ReleaseError("Wrong version, upstream_commit or port_commit in provenance.json")
    expected = {}
    for line in files[CHECKSUMS].read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](\S+)", line)
        if not match or match[2] in expected:
            raise ReleaseError("Malformed or duplicate SHA256SUMS.txt entry")
        expected[match[2]] = match[1].lower()
    if expected.keys() != files.keys() - {CHECKSUMS}:
        raise ReleaseError("SHA256SUMS.txt must cover each other asset exactly once")

    results = {}
    for name, path in sorted(files.items()):
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while block := f.read(1024**2):
                digest.update(block)
        if name != CHECKSUMS and digest.hexdigest() != expected[name]:
            raise ReleaseError(f"Local SHA-256 mismatch: {name}")
        results[name] = Asset(path, path.stat().st_size, digest.hexdigest())
    return results


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Never send the workflow token to a second host on a redirect.
        return None


class GitHub:
    def __init__(self, repo, token, ref, port):
        self.repo = repo
        self.token = token
        self.ref = ref
        self.port = port
        self.opener = urllib.request.build_opener(NoRedirect())

    def verify_head(self):
        metadata = self.request("GET", "")
        branch = metadata.get("default_branch")
        if not branch or metadata.get("full_name") != self.repo or self.ref != f"refs/heads/{branch}":
            raise ReleaseError("Publish only from the repository's default branch")
        head = self.request("GET", "/git/ref/heads/" + urllib.parse.quote(branch, safe="/"))
        obj = head.get("object") or {}
        if head.get("ref") != self.ref or obj.get("type") != "commit" or obj.get("sha") != self.port:
            raise ReleaseError("Default branch HEAD does not match this build's GITHUB_SHA")

    def request(self, method, route, *, data=None, asset=None, missing_ok=False):
        # A newer commit can arrive during a long upload, or between retries.
        if method != "GET":
            self.verify_head()
        host = "uploads.github.com" if asset else "api.github.com"
        url = f"https://{host}/repos/{self.repo}{route}"
        headers = {"Authorization": f"Bearer {self.token}",
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        with ExitStack() as stack:
            body = None
            if asset:
                body = stack.enter_context(asset.path.open("rb"))
                headers["Content-Length"] = str(asset.size)
                headers["Content-Type"] = "application/octet-stream"
            elif data is not None:
                body = json.dumps(data).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=300 if asset else 45) as response:
                    if method == "DELETE" and response.status == 204:
                        return None
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                exc.close()
                if exc.code == 404 and missing_ok:
                    return None
                msg = f"GitHub {method} {route} returned HTTP {exc.code}"
                delay = exc.headers.get("Retry-After", "0")
                if exc.code in (408, 429, 500, 502, 503, 504) or (exc.code == 403 and delay != "0"):
                    if delay.isdigit() and int(delay) <= 120:
                        raise Retryable(msg, int(delay)) from exc
                raise ReleaseError(msg) from exc
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
                raise Retryable(f"GitHub {method} {route} failed") from exc

    def pages(self, route):
        page = 1
        while True:
            rows = self.request("GET", f"{route}?per_page=100&page={page}")
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ReleaseError(f"Invalid GitHub listing: {route}")
            yield from rows
            if len(rows) < 100:
                return
            page += 1


def verify_remote(api, route, assets, *, complete, check_draft=None):
    seen = set()
    starters = {}
    for item in api.pages(route + "/assets"):
        name = item.get("name")
        if name not in assets or name in seen or name in starters:
            raise ReleaseError(f"Unexpected or duplicate remote asset: {name}")
        if (not complete and check_draft and item.get("state") == "starter" and
                item.get("size") == 0 and not item.get("digest") and
                type(item.get("id")) is int and item["id"] > 0):
            starters[name] = item["id"]
            continue
        local = assets[name]
        if (item.get("state") != "uploaded" or item.get("size") != local.size or
                item.get("digest") != "sha256:" + local.digest):
            raise ReleaseError(f"Remote asset incomplete or conflicting: {name}")
        seen.add(name)
    if complete and seen != assets.keys():
        raise ReleaseError(f"Missing remote assets: {sorted(assets.keys() - seen)}")
    # HTTP 502 can leave an empty placeholder that prevents a second upload.
    # Only remove that exact placeholder in this build's verified draft.
    for name, asset_id in starters.items():
        endpoint = f"/releases/assets/{asset_id}"
        item = api.request("GET", endpoint)
        if (item.get("id") != asset_id or item.get("name") != name or item.get("state") != "starter"
                or item.get("size") != 0 or item.get("digest")):
            raise ReleaseError(f"Upload state changed: {name}")
        check_draft()
        api.request("DELETE", endpoint)
    return seen


def verify_tag(api, tag, port, *, required=False):
    ref = api.request("GET", f"/git/ref/tags/{tag}", missing_ok=True)
    if ref is None and not required:
        return False
    if not ref or ref.get("ref") != f"refs/tags/{tag}":
        raise ReleaseError(f"Missing or unexpected Git tag: {tag}")
    obj = ref["object"]
    for _ in range(5):
        if obj.get("type") != "tag" or not SHA.fullmatch(obj.get("sha", "")):
            break
        obj = api.request("GET", "/git/tags/" + obj["sha"])["object"]
    if obj.get("type") != "commit" or obj.get("sha") != port:
        raise ReleaseError(f"Git tag {tag} does not target {port}")
    return True


def sync(api, version, commit, port, assets, source_only=False, overlay=False):
    if source_only:
        tag = f"v{version}-windows-source"
        name = f"SageMath {version} Windows source preview"
        intro = ("This prerelease contains Windows port sources and patches only. "
                 "It does not provide a Windows executable. See build-reports.zip for test results.")
    elif overlay:
        tag = f"v{version}-win64-extensions"
        name = (f"SageMath {version} Windows x64 extensions only · Dependency downloads and local builds required"
                "｜仅含 Windows 扩展，需下载依赖并在本机编译外部组件")
        intro = (
            "This package contains Sage extensions compiled from source for Windows x64. "
            "It cannot run on its own. Installation with Install-SageMath.ps1 requires downloading "
            "dependencies and building external components on your computer. The extension archive "
            "excludes third-party runtimes and prebuilt DLLs.\n\n"
            "此包仅含从 Sage 源码编译的 Windows x64 扩展，无法独立运行。使用 Install-SageMath.ps1 安装时，"
            "需要下载依赖并在本机编译外部组件。扩展包不含第三方运行环境和预编译的依赖 DLL。"
        )
    else:
        tag = f"v{version}-win64"
        name = f"SageMath {version} for Windows x64"
        intro = f"Native Windows build of SageMath {version}."
    body = (f"{intro}\n\n"
            f"Upstream commit `{commit}`\n\nWindows port commit `{port}`\n\n"
            f"SHA-256 of {CHECKSUMS} `{assets[CHECKSUMS].digest}`")
    target = {"tag_name": tag, "target_commitish": port}

    def validate(release):
        if (not isinstance(release, dict) or type(release.get("id")) is not int or
                type(release.get("draft")) is not bool or release.get("prerelease") is not source_only or
                not target.items() <= release.items()):
            raise ReleaseError(f"Wrong release tag, target or status for {tag}")
        if release["draft"] and (release.get("name") != name or
                                 (release.get("body") or "").replace("\r\n", "\n") != body):
            raise ReleaseError(f"Draft {tag} belongs to a different build")

    verify_tag(api, tag, port)
    # The GET-by-tag endpoint excludes drafts. List all releases, including drafts.
    matches = [r for r in api.pages("/releases") if r.get("tag_name") == tag]
    if len(matches) > 1:
        raise ReleaseError(f"Multiple releases found for {tag}")
    if matches:
        release = matches[0]
    else:
        release = api.request("POST", "/releases",
                              data={**target, "name": name, "body": body,
                                    "draft": True, "prerelease": source_only})
    validate(release)
    route = f"/releases/{release['id']}"
    if not release["draft"]:
        verify_tag(api, tag, port, required=True)
        verify_remote(api, route, assets, complete=True)
        return f"Already published and verified {tag}"

    def check_draft():
        current = api.request("GET", route)
        validate(current)
        if current["id"] != release["id"] or not current["draft"]:
            raise ReleaseError(f"Draft {tag} changed during upload")

    seen = verify_remote(api, route, assets, complete=False, check_draft=check_draft)
    for filename, asset in assets.items():
        if filename in seen:
            continue
        print(f"Uploading {filename} ({asset.size} bytes)", flush=True)
        query = urllib.parse.urlencode({"name": filename})
        api.request("POST", f"{route}/assets?{query}", asset=asset)
    verify_remote(api, route, assets, complete=True)

    # An existing tag overrides target_commitish. Pin the ref without ever
    # force-updating it, and check it again immediately before publication.
    if not verify_tag(api, tag, port):
        api.request("POST", "/git/refs", data={"ref": f"refs/tags/{tag}", "sha": port})
    check_draft()
    verify_remote(api, route, assets, complete=True)
    verify_tag(api, tag, port, required=True)
    api.request("PATCH", route, data={"draft": False})
    published = api.request("GET", route)
    validate(published)
    if published["id"] != release["id"] or published["draft"]:
        raise ReleaseError(f"Could not verify publication of {tag}")
    verify_tag(api, tag, port, required=True)
    verify_remote(api, route, assets, complete=True)
    return f"Published and verified {tag}"


def publish(version, commit, assets, source_only=False, overlay=False):
    env = os.environ
    repo, port = env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_SHA", "")
    if (env.get("GITHUB_ACTIONS") != "true" or not env.get("GH_TOKEN") or
            env.get("GITHUB_SERVER_URL") != "https://github.com" or
            env.get("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch", "push"} or
            not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII) or not SHA.fullmatch(port)):
        raise ReleaseError("Publication requires a trusted GitHub Actions job with GH_TOKEN")
    api = GitHub(repo, env["GH_TOKEN"], env.get("GITHUB_REF"), port)
    for attempt in range(5):
        try:
            api.verify_head()
            return sync(api, version, commit, port, assets, source_only, overlay)
        except Retryable as exc:
            if attempt == 4:
                raise
            delay = max(2 ** (attempt + 1), exc.delay)
            print(f"{exc}. Rechecking GitHub in {delay}s", file=sys.stderr)
            time.sleep(delay)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True, help="Full upstream Sage commit SHA")
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true", help="Validate locally without network access")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source-only", action="store_true", help="Source preview prerelease without binaries")
    mode.add_argument("--overlay", action="store_true", help="Sage extensions requiring local dependency builds")
    args = parser.parse_args(argv)
    assets = check_assets(args.assets, args.version, args.commit, os.environ.get("GITHUB_SHA"),
                          source_only=args.source_only, overlay=args.overlay)
    print(f"Verified {len(assets)} local assets")
    if not args.check_only:
        print(publish(args.version, args.commit, assets, source_only=args.source_only, overlay=args.overlay))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ReleaseError) as exc:
        sys.exit(f"Release stopped. {exc}")
