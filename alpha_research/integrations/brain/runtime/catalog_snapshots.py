"""Account-bound canonical catalog snapshots with verified scope and age."""

from datetime import datetime, timedelta, timezone
from collections import OrderedDict
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Lock, RLock
from weakref import WeakValueDictionary
from alpha_research.progress import write_progress
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


_THREAD_LOCKS = WeakValueDictionary()
_THREAD_LOCKS_GUARD = Lock()


class CatalogSnapshotRepository:
    CATALOG_MAX_AGE = timedelta(days=7)

    def __init__(self, root, identity):
        self.root = Path(root).resolve()
        self.identity = identity
        # Account-runtime L1: decoded operator snapshots only. All callers
        # still read exact bytes and validate identity, age and pinned digest.
        # Bound memory even if many versions are active simultaneously.
        self._operator_cache = OrderedDict()
        with _THREAD_LOCKS_GUARD:
            self._thread_lock = _THREAD_LOCKS.setdefault(str(self.root), RLock())

    @contextmanager
    def lease(self):
        # The OS lease excludes other processes; serialize account worker
        # threads first, including separate runtimes sharing this checkout.
        with self._thread_lock, SingleWriterLock(self.root / ".catalog.lock"):
            yield

    def account_namespace(self):
        return self.identity.namespace(self.root / ".catalog-snapshot-key")

    def path_for(self, relative):
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise PlatformError("invalid catalog snapshot location")
        if relative.parts[0] == "fields":
            relative = Path("data_fields", *relative.parts[1:])
        elif relative == Path("catalogs", "operators.json"):
            relative = Path("operator", relative.name)
        elif relative.parts[0] == "catalogs":
            relative = Path("datasets", *relative.parts[1:])
        path = self.root / relative
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise PlatformError("catalog snapshot path is symlinked")
        return path

    def cached(self, path, expected, rows_key):
        return self._read_snapshot(path, expected, rows_key)

    def _read_snapshot(self, path, expected, rows_key, *, historical=False):
        if path is None:
            return None, None, "缓存不存在"
        try:
            payload = LocalFileSystem.path(path).read_bytes()
            cached_operator = (
                self._operator_cache.get(path) if rows_key == "operators" else None
            )
            if cached_operator is not None and cached_operator[0] == payload:
                _, snapshot, digest = cached_operator
                self._operator_cache.move_to_end(path)
            else:
                snapshot = json.loads(payload.decode("utf-8"))
                digest = hashlib.sha256(payload).hexdigest()
        except FileNotFoundError:
            return None, None, "缓存不存在"
        except (OSError, ValueError):
            return None, None, "缓存无效或无法读取"
        if not isinstance(snapshot, dict):
            return None, None, "缓存内容或范围校验失败"
        metadata, rows = snapshot.get("metadata"), snapshot.get(rows_key)
        account = self.account_namespace()
        if isinstance(metadata, dict) and (
            account is None or metadata.get("account_namespace") != account
        ):
            return None, None, "缓存账号校验不通过"
        identity = "name" if rows_key == "operators" else "id"
        if (
            not isinstance(metadata, dict)
            or any(metadata.get(name) != value for name, value in expected.items())
            or metadata.get("complete") is not True
            or not isinstance(rows, list)
            or type(metadata.get("count")) is not int
            or metadata["count"] != len(rows)
            or any(
                not isinstance(row, dict)
                or not isinstance(row.get(identity), str)
                or not row[identity].strip()
                for row in rows
            )
            or (
                not rows
                if rows_key == "operators"
                else len({row["id"] for row in rows}) != len(rows)
            )
        ):
            return None, None, "缓存内容或范围校验失败"
        try:
            fetched = datetime.fromisoformat(metadata["fetched_at"])
            if fetched.utcoffset() is None:
                return None, None, "快照时间缺少时区"
            age = datetime.now(timezone.utc) - fetched
            if age < timedelta(0):
                return None, None, "快照时间晚于当前时间"
            if not historical and age > self.CATALOG_MAX_AGE:
                return None, None, "缓存已过期"
        except (KeyError, ValueError, TypeError):
            return None, None, "快照时间无效"
        if rows_key == "operators":
            self._operator_cache[path] = (payload, snapshot, digest)
            self._operator_cache.move_to_end(path)
            while len(self._operator_cache) > 8:
                self._operator_cache.popitem(last=False)
            # Never let a workflow mutate the shared decoded snapshot.
            return deepcopy(snapshot), digest, None
        return snapshot, digest, None

    def verified_archive(self, digest, expected, rows_key):
        """Historical verification only: no freshness admission or fallback to latest."""
        path = self.version_path(digest)
        with self.lease():
            snapshot, measured, _ = self._read_snapshot(path, expected, rows_key, historical=True)
        if snapshot is None or measured != digest:
            raise PlatformError("archived catalog evidence unavailable or damaged")
        return snapshot

    def save(self, query, rows):
        account = self.account_namespace()
        if account is None:
            raise PlatformError(
                "BRAIN account identity is required for catalog snapshots"
            )
        snapshot = {
            "metadata": {
                **query.expected,
                "account_namespace": account,
                "complete": True,
                "count": len(rows),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            },
            query.rows_key: rows,
        }
        if query.scope is not None and query.rows_key == "rows":
            snapshot["scope"] = query.scope
        path = self.path_for(query.relative)
        # Preserve the exact prior bytes for legacy references before moving
        # the shared latest snapshot. Unknown simulation receipts are untouched.
        if path.is_file():
            self.archive(path)
        atomic_write_json(path, snapshot)
        return snapshot

    def version_path(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PlatformError("invalid catalog snapshot digest")
        return self.path_for(Path("catalog_versions", digest[:2], digest + ".json"))

    def archive(self, source):
        """Publish exact bytes once. Caller owns the catalog lease."""
        payload = LocalFileSystem.path(source).read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        target = self.version_path(digest)
        native = LocalFileSystem.path(target)
        if native.exists():
            if native.read_bytes() != payload:
                raise PlatformError("immutable catalog snapshot checksum mismatch")
            return target, digest
        native.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".catalog-", dir=native.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, native)
            if os.name == "posix":
                directory = os.open(native.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return target, digest

    def _pins(self, root):
        path = Path(root) / "catalog-pins.json"
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise PlatformError("pinned catalog evidence is unavailable")
        try:
            pins = json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise PlatformError("pinned catalog evidence is unavailable") from exc
        if not isinstance(pins, dict):
            raise PlatformError("pinned catalog evidence is unavailable")
        return pins

    def _remember(self, root, relative, reference):
        pins = self._pins(root)
        key = relative.as_posix()
        if key in pins and pins[key] != reference:
            raise PlatformError("pinned catalog evidence is unavailable")
        if key not in pins:
            pins[key] = reference
            atomic_write_json(Path(root) / "catalog-pins.json", pins)

    def pin(self, root, relative, reference):
        # Journal first: interruption before publishing the ref cannot turn an
        # admitted catalog into a fresh lookup on the next execution.
        self._remember(root, relative, reference)
        atomic_write_json(Path(root) / relative.with_suffix(".ref.json"), reference)

    def referenced(self, root, relative, expected, rows_key, *, remember=False, historical=False):
        """Read a pinned version; a broken/expired reference never becomes a miss."""
        pins = self._pins(root)
        key = relative.as_posix()
        reference_path = Path(root) / relative.with_suffix(".ref.json")
        if any(path.is_symlink() for path in (reference_path, *reference_path.parents)):
            raise PlatformError("catalog reference path is symlinked")
        try:
            reference = json.loads(LocalFileSystem.path(reference_path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            if key in pins or (rows_key in {"fields", "operators"}
                    and any((Path(root) / "batches").glob("*.request.json"))):
                raise PlatformError("pinned catalog evidence is unavailable")
            return None
        except (OSError, ValueError) as exc:
            raise PlatformError("pinned catalog evidence is unavailable") from exc
        if not isinstance(reference, dict):
            raise PlatformError("pinned catalog evidence is unavailable")
        if key in pins and pins[key] != reference:
            raise PlatformError("pinned catalog evidence is unavailable")
        digest = reference.get("sha256")
        version = self.version_path(digest)
        canonical = self.path_for(relative)
        if reference.get("snapshot_ref") not in {str(version), str(canonical)}:
            raise PlatformError("pinned catalog evidence is unavailable")
        if reference["snapshot_ref"] == str(version) and pins.get(key) != reference:
            raise PlatformError("pinned catalog evidence is unavailable")
        # Only legacy canonical references may fall back to the exact archived
        # hash. A missing version reference must not silently bind another file.
        path = (version if reference["snapshot_ref"] == str(version) or version.exists()
                else canonical)
        if historical:
            if path != version or pins.get(key) != reference:
                raise PlatformError("historical evidence requires an archived and journaled pin")
            snapshot, measured, reason = self._read_snapshot(path, expected, rows_key, historical=True)
        else:
            snapshot, measured, reason = self.cached(path, expected, rows_key)
        if (snapshot is None or measured != digest
                or reference.get("fetched_at") != snapshot["metadata"]["fetched_at"]):
            write_progress(f"原研究目录证据不可用 · {reason or '摘要或获取时间不匹配'}")
            raise PlatformError("pinned catalog evidence is unavailable")
        # The caller holds the catalog lease. A matching journal entry was
        # already read and verified above; only legacy, unjournaled references
        # need a second read/write to register their evidence. Keep all byte,
        # digest, account, scope and expiry checks on every referenced read.
        if remember and key not in pins:
            self._remember(root, relative, reference)
        return snapshot, path, digest
