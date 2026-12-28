#!/usr/bin/env python3
"""Fetch and verify the currently published RPM repository metadata."""

from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET


class FetchError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            "curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
            "--retry-delay", "2", "--connect-timeout", "30", "--max-time", "600",
            "--output", str(target), url,
        ],
        check=False,
    )
    if result.returncode:
        raise FetchError(f"download failed ({result.returncode}): {url}")


def decompress(data: bytes, href: str) -> bytes:
    if href.endswith(".gz"):
        return gzip.decompress(data)
    if href.endswith(".xz"):
        return lzma.decompress(data)
    if href.endswith(".bz2"):
        return bz2.decompress(data)
    if href.endswith(".xml"):
        return data
    raise FetchError(f"unsupported RPM metadata compression: {href}")


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def fetch(args: argparse.Namespace) -> None:
    base = args.baseurl.rstrip("/") + "/"
    output = Path(args.output)
    repodata = output / "repodata"
    repodata.mkdir(parents=True, exist_ok=True)
    repomd_path = repodata / "repomd.xml"
    signature_path = repodata / "repomd.xml.asc"
    download(urllib.parse.urljoin(base, "repodata/repomd.xml"), repomd_path)
    download(urllib.parse.urljoin(base, "repodata/repomd.xml.asc"), signature_path)
    result = subprocess.run(
        ["gpg", "--verify", str(signature_path), str(repomd_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise FetchError(
            "current repomd.xml signature is invalid: "
            + (result.stderr.strip() or result.stdout.strip())
        )

    root = ET.fromstring(repomd_path.read_bytes())
    wanted = {"primary", "filelists", "other"}
    found: set[str] = set()
    for data in root:
        if localname(data.tag) != "data" or data.get("type") not in wanted:
            continue
        kind = data.get("type", "")
        location = next((node for node in data if localname(node.tag) == "location"), None)
        checksum = next((node for node in data if localname(node.tag) == "checksum"), None)
        open_checksum = next(
            (node for node in data if localname(node.tag) == "open-checksum"), None
        )
        if location is None or not location.get("href") or checksum is None or not checksum.text:
            raise FetchError(f"published repomd.xml has incomplete {kind} metadata")
        href = location.get("href", "")
        relative_path = Path(urllib.parse.urlparse(href).path.lstrip("/"))
        if not relative_path.parts or ".." in relative_path.parts:
            raise FetchError(f"published {kind} metadata has an unsafe location: {href}")
        target = output / relative_path
        download(urllib.parse.urljoin(base, href), target)
        if sha256(target) != checksum.text.strip():
            raise FetchError(f"published {kind} metadata fails its SHA256")
        opened = decompress(target.read_bytes(), href)
        if open_checksum is not None and open_checksum.text:
            if hashlib.sha256(opened).hexdigest() != open_checksum.text.strip():
                raise FetchError(f"published {kind} metadata fails its open SHA256")
        ET.fromstring(opened)
        found.add(kind)
    if found != wanted:
        raise FetchError(f"published repomd.xml lacks metadata types: {sorted(wanted - found)}")
    print("Fetched and verified signed repodata: primary, filelists, other")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseurl", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        fetch(args)
    except (FetchError, OSError, ET.ParseError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
