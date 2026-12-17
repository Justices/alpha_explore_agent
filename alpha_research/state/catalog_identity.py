"""Resolve an existing catalog namespace without provisioning identity keys."""
import hashlib
import hmac

from alpha_research.state.filesystem import LocalFileSystem as FS


def existing_namespace(path, account):
    if not isinstance(account, str) or not account or not FS.is_symlink_free(path):
        return None
    try:
        key = FS.path(path).read_bytes()
    except OSError:
        return None
    return hmac.new(key, account.encode(), hashlib.sha256).hexdigest() if len(key) == 32 else None
