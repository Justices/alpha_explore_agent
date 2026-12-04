"""Recoverable physical deletion of explicitly owned local state."""

import base64
import hashlib
import os
from pathlib import Path
import shutil
from tempfile import mkstemp
from uuid import uuid4

from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.store import atomic_write_json, read_json


class LocalDeletionTransaction:
    """Persist a plan before moving; remove backups only after publication."""

    def __init__(self, root, paths, *, key=None, replacements=None):
        self.root = LocalFileSystem.resolve(root)
        self.key = key or "local:" + uuid4().hex
        self.replacements = {self._checked(p): data for p, data in (replacements or {}).items()}
        checked = sorted({self._checked(p) for p in paths} | set(self.replacements),
                         key=lambda p: (len(p.parts), str(p)))
        self.paths = []
        for path in checked:
            if not any(path.is_relative_to(parent) for parent in self.paths):
                self.paths.append(path)
        if any(path not in self.paths for path in self.replacements):
            raise ValueError("替换文件不能位于待删除目录内")

    def _checked(self, value):
        path = LocalFileSystem.logical(Path(value).absolute())
        if (path == self.root or not path.is_relative_to(self.root)
                or LocalFileSystem.resolve(path) != path
                or LocalFileSystem.path(path).is_symlink()):
            raise ValueError("删除路径超出所属研究目录或经过符号链接")
        return path

    @property
    def digest(self):
        return hashlib.sha256(self.key.encode()).hexdigest()

    def _cleanup_marker(self):
        return self._checked(self.root / "state/deletion_intents" / (self.digest + ".json"))

    def _save(self, plan, phase):
        plan["phase"] = phase
        atomic_write_json(self._cleanup_marker(), plan)

    def _staging(self, plan):
        staging = self._checked(plan["staging"])
        if staging.parent != self.root or not staging.name.startswith(".delete-research-" + self.digest + "-"):
            raise ValueError("删除清理目录与研究不匹配")
        return staging

    def _pairs(self, plan):
        staging = self._staging(plan)
        for value in plan["paths"]:
            source = self._checked(value)
            if source.is_relative_to(staging) or source == self._cleanup_marker():
                raise ValueError("删除清理计划包含自身")
            yield source, self._checked(staging / "original" / source.relative_to(self.root))

    @classmethod
    def finish_pending(cls, root, key):
        transaction = cls(root, [], key=key)
        marker = transaction._cleanup_marker()
        if not LocalFileSystem.path(marker).exists():
            return False
        plan = read_json(marker)
        if (not isinstance(plan, dict)
                or set(plan) != {"schema_version", "key", "staging", "phase", "paths", "replacements"}
                or plan["schema_version"] != 2 or plan["key"] != key
                or plan["phase"] not in {"moving", "publishing", "purging", "rolling_back"}
                or not isinstance(plan["paths"], list) or not isinstance(plan["replacements"], dict)):
            raise ValueError("删除清理记录无效")
        transaction._staging(plan)
        list(transaction._pairs(plan))
        if not set(plan["replacements"]).issubset(plan["paths"]):
            raise ValueError("删除清理替换路径无效")
        if plan["phase"] == "rolling_back":
            transaction._rollback(plan)
            return False
        transaction._finish(plan)
        return True

    def _rollback(self, plan):
        for source, target in reversed(list(self._pairs(plan))):
            if LocalFileSystem.path(target).exists():
                if LocalFileSystem.path(source).exists():
                    raise ValueError("删除回滚路径已被其他写入占用")
                LocalFileSystem.path(target).rename(LocalFileSystem.path(source))
        self._purge(plan)

    def _purge(self, plan):
        staging = self._staging(plan)
        if LocalFileSystem.path(staging).exists():
            shutil.rmtree(LocalFileSystem.path(staging))
        LocalFileSystem.path(self._cleanup_marker()).unlink()

    def _publish(self, path, data, plan):
        path = LocalFileSystem.path(self._checked(path))
        if path.exists():
            # A previous publication may have committed before a crash. Any
            # different bytes belong to a concurrent writer and must survive.
            if path.read_bytes() == data:
                return
            raise ValueError("共享文件在删除期间已有新写入，已保留；请核对后继续清理")
        staging = LocalFileSystem.path(self._staging(plan))
        staging.mkdir(parents=True, exist_ok=True)
        fd, temporary = mkstemp(prefix="rewrite-", dir=staging)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _finish(self, plan):
        if plan["phase"] == "moving":
            try:
                for source, target in self._pairs(plan):
                    if LocalFileSystem.path(target).exists():
                        if LocalFileSystem.path(source).exists():
                            raise ValueError("删除路径在执行期间被其他写入占用")
                        continue
                    if not LocalFileSystem.path(source).exists():
                        continue
                    LocalFileSystem.path(target.parent).mkdir(parents=True, exist_ok=True)
                    LocalFileSystem.path(source).rename(LocalFileSystem.path(target))
            except BaseException:
                self._save(plan, "rolling_back")
                self._rollback(plan)
                raise
            self._save(plan, "publishing")
        if plan["phase"] == "publishing":
            for path, encoded in plan["replacements"].items():
                self._publish(path, base64.b64decode(encoded, validate=True), plan)
            self._save(plan, "purging")
        self._purge(plan)

    def execute(self):
        if self.finish_pending(self.root, self.key):
            return
        for path in self.paths:
            self._checked(path)
        staging = self.root / (".delete-research-" + self.digest + "-" + uuid4().hex)
        plan = {"schema_version": 2, "key": self.key, "staging": str(staging),
                "phase": "moving", "paths": [str(p) for p in self.paths],
                "replacements": {str(p): base64.b64encode(data).decode("ascii")
                                 for p, data in self.replacements.items()}}
        # There is no rename before this fsynced intent, including task.json.
        self._save(plan, "moving")
        self._finish(plan)

