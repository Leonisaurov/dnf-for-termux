"""Safe mapping from RPM metadata hrefs to files in a local repo cache."""

from pathlib import Path, PurePosixPath
import urllib.parse


class RepoPathError(ValueError):
    pass


def local_metadata_path(output: Path, href: str) -> Path:
    """Map relative, root-relative, or absolute-URL hrefs under output."""
    parsed = urllib.parse.urlparse(href)
    relative = PurePosixPath(parsed.path.lstrip("/"))
    if not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
        raise RepoPathError(f"unsafe RPM metadata location: {href}")
    root = output.resolve()
    target = root.joinpath(*relative.parts).resolve()
    if not target.is_relative_to(root):
        raise RepoPathError(f"unsafe RPM metadata location: {href}")
    return target
