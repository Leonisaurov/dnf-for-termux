"""Safe mapping from RPM metadata hrefs to files in a local repo cache."""

from pathlib import Path, PurePosixPath
import urllib.parse


class RepoPathError(ValueError):
    pass


PAGES_ORIGIN = ("https", "leonisaurov.github.io", 443)
PAGES_PREFIX = "/dnf-for-termux/rpm/"
RELEASE_ORIGIN = ("https", "github.com", 443)
RELEASE_PREFIX = "/Leonisaurov/dnf-for-termux/releases/download/"


def resolve_repo_url(base: str, href: str) -> str:
    """Resolve repository hrefs only to the owner-controlled HTTPS RPM sources."""
    base_url = urllib.parse.urlsplit(base)
    if (base_url.scheme, (base_url.hostname or "").lower(), base_url.port or 443) != PAGES_ORIGIN:
        raise RepoPathError(f"untrusted RPM repository base URL: {base}")
    if base_url.username or base_url.password or base_url.query or base_url.fragment:
        raise RepoPathError(f"invalid RPM repository base URL: {base}")
    base_path = base_url.path.rstrip("/") + "/"
    if not base_path.startswith(PAGES_PREFIX):
        raise RepoPathError(f"RPM repository base URL is outside the published repo: {base}")

    resolved = urllib.parse.urlsplit(urllib.parse.urljoin(base_url.geturl().rstrip("/") + "/", href))
    origin = (resolved.scheme, (resolved.hostname or "").lower(), resolved.port or 443)
    if resolved.username or resolved.password or resolved.query or resolved.fragment:
        raise RepoPathError(f"unsafe RPM repository URL: {href}")
    path = urllib.parse.unquote(resolved.path)
    safe_parts = path.split("/")
    if any(part in (".", "..") for part in safe_parts):
        raise RepoPathError(f"unsafe RPM repository URL path: {href}")
    pages_ok = origin == PAGES_ORIGIN and path.startswith(PAGES_PREFIX)
    release_ok = origin == RELEASE_ORIGIN and path.startswith(RELEASE_PREFIX)
    if not (pages_ok or release_ok):
        raise RepoPathError(f"RPM URL is outside approved HTTPS sources: {href}")
    return urllib.parse.urlunsplit((resolved.scheme, resolved.netloc, resolved.path, "", ""))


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
