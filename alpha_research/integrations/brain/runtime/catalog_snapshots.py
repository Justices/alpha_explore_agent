"""Account-bound canonical catalog snapshots with verified scope and age."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


class CatalogSnapshotRepository:
    CATALOG_MAX_AGE = timedelta(days=7)

    def __init__(self, root, identity):
        self.root = Path(root).resolve()
        self.identity = identity

    def lease(self):
        return SingleWriterLock(self.root / ".catalog.lock")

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
        if path is None:
            return None, None, "缓存不存在"
        try:
            payload = path.read_bytes()
            snapshot = json.loads(payload.decode("utf-8"))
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
            if age > self.CATALOG_MAX_AGE:
                return None, None, "缓存已过期"
        except (KeyError, ValueError, TypeError):
            return None, None, "快照时间无效"
        return snapshot, hashlib.sha256(payload).hexdigest(), None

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
        atomic_write_json(self.path_for(query.relative), snapshot)
        return snapshot
