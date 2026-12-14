"""Strict static file resolver for the optional, built Vue Workbench preview.

Only the Vite index and fingerprinted asset basename paths can be served.
This module has no access to Agent state, credentials, or HTTP request bodies.
"""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

DIST_ROOT = Path(__file__).resolve().parents[1] / "frontend" / "dist"
_ASSET_PATTERN = re.compile(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:js|css|svg|png|woff2)")


def resolve_vue_asset(url, *, dist_root=None):
    """Return (verified file, content type); raise ValueError or FileNotFoundError."""
    root = DIST_ROOT if dist_root is None else Path(dist_root)
    pathname = urlsplit(url).path
    if pathname in ("/vue", "/vue/"):
        relative = "index.html"
    elif pathname.startswith("/vue/assets/"):
        relative = unquote(pathname[len("/vue/"):])
        if not _ASSET_PATTERN.fullmatch(relative) or "/." in relative:
            raise ValueError("invalid Vue asset path")
    else:
        raise ValueError("not a Vue resource")

    # Reject symlinked output roots and files, including intermediate directories.
    if root.is_symlink() or (root / "assets").is_symlink():
        raise ValueError("symlinked Vue asset directory")
    file = root / relative
    if file.is_symlink() or not file.is_file():
        raise FileNotFoundError(relative)
    if not file.resolve().is_relative_to(root.resolve()):
        raise ValueError("Vue asset escapes build root")
    suffix = file.suffix
    content_types = {
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".woff2": "font/woff2",
    }
    return file, content_types[suffix]
