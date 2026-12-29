#!/usr/bin/env python3
"""Download one pinned Actions artifact without forwarding credentials to blob storage."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request


class ArtifactError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def get_json(url: str, token: str) -> dict:
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def download(repo: str, run_id: int, artifact_id: int, expected_digest: str,
             expected_name: str, token: str, output: Path,
             metadata_output: Path | None = None) -> dict:
    api = f"https://api.github.com/repos/{repo}/actions/artifacts/{artifact_id}"
    metadata = get_json(api, token)
    if metadata.get("id") != artifact_id or metadata.get("name") != expected_name:
        raise ArtifactError("artifact ID or name differs from the requested pin")
    if metadata.get("expired") or metadata.get("workflow_run", {}).get("id") != run_id:
        raise ArtifactError("artifact is expired or belongs to a different workflow run")
    digest = metadata.get("digest", "")
    if digest != expected_digest or not digest.startswith("sha256:"):
        raise ArtifactError(f"artifact digest differs from pin: {digest}")

    request = urllib.request.Request(
        api + "/zip",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    opener = urllib.request.build_opener(NoRedirect)
    try:
        response = opener.open(request, timeout=60)
    except urllib.error.HTTPError as error:
        if error.code != 302:
            raise ArtifactError(f"artifact archive endpoint returned HTTP {error.code}") from error
        location = error.headers.get("Location")
        error.close()
    else:
        response.close()
        raise ArtifactError("artifact archive endpoint did not return a signed redirect")
    parsed = urllib.parse.urlparse(location or "")
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".blob.core.windows.net"):
        raise ArtifactError("artifact redirect host is outside the GitHub Actions blob allowlist")

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    hasher = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(location, timeout=120) as response, temporary.open("wb") as target:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                target.write(block)
                hasher.update(block)
                size += len(block)
        actual = "sha256:" + hasher.hexdigest()
        if actual != digest:
            raise ArtifactError(f"downloaded archive digest mismatch: {actual}")
        if size <= 0:
            raise ArtifactError("downloaded artifact is empty")
        temporary.replace(output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    result = {"id": artifact_id, "run_id": run_id, "name": expected_name,
              "digest": digest, "size_in_bytes": size,
              "workflow_head_sha": metadata.get("workflow_run", {}).get("head_sha"),
              "expires_at": metadata.get("expires_at")}
    if metadata_output:
        metadata_output.parent.mkdir(parents=True, exist_ok=True)
        metadata_output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--artifact-id", type=int, required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--metadata-output", type=Path)
    args = parser.parse_args()
    token = __import__("os").environ.get("GITHUB_TOKEN", "")
    if not token:
        print("download-verified-action-artifact: GITHUB_TOKEN is required", file=sys.stderr)
        return 2
    try:
        result = download(args.repo, args.run_id, args.artifact_id, args.digest,
                          args.name, token, args.output.resolve(),
                          args.metadata_output.resolve() if args.metadata_output else None)
    except (ArtifactError, OSError, urllib.error.URLError, json.JSONDecodeError) as error:
        print(f"download-verified-action-artifact: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
