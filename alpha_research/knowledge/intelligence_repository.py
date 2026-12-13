"""Content-addressed intelligence knowledge with explicit compare-and-set.

The repository owns durability, not semantic authority. Application use cases
obtain retained platform evidence before publishing; no model/platform calls
are made while holding the short per-entity writer lease.
"""
from pathlib import Path
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, digest_value, proposal
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock


class IntelligenceRepository:
    def __init__(self, root):
        self.root = Path(root) / "intelligence"

    @staticmethod
    def _safe(path):
        if any(FS.path(item).is_symlink() for item in (path, *path.parents)):
            raise ValueError("untrusted intelligence knowledge path")
        return path

    def _directory(self, key):
        if not isinstance(key, KnowledgeKey):
            raise ValueError("knowledge key required")
        namespace = fingerprint_json([key.account_namespace, key.origin])
        return self._safe(self.root / namespace / key.kind / fingerprint_json(key.payload()))

    @staticmethod
    def _checked(key, record):
        if not isinstance(record, dict) or record.get("key") != key.payload():
            raise ValueError("knowledge identity mismatch")
        rebuilt = proposal(key, record["evidence"], record["body"], record["producer"])
        if rebuilt != record:
            raise ValueError("invalid or unsupported knowledge record")
        return record

    def version(self, key, digest):
        path = self._safe(self._directory(key) / "versions" / (digest_value(digest) + ".json"))
        if not FS.path(path).exists():
            return {"status": "NOT_FOUND", "sha256": digest}
        record = self._checked(key, read_json(path))
        if fingerprint_json(record) != digest:
            raise ValueError("knowledge version checksum mismatch")
        return {"status": "AVAILABLE", "sha256": digest, "record": record}

    def latest(self, key):
        path = self._safe(self._directory(key) / "latest.json")
        if not FS.path(path).exists():
            return {"status": "NOT_FOUND", "sha256": None}
        pointer = read_json(path)
        if not isinstance(pointer, dict) or set(pointer) != {"sha256"}:
            raise ValueError("invalid knowledge latest pointer")
        result = self.version(key, pointer["sha256"])
        if result["status"] != "AVAILABLE":
            raise ValueError("knowledge latest version unavailable")
        return result

    def publish(self, key, record, *, expected):
        if expected is not None:
            digest_value(expected)
        self._checked(key, record)
        digest = fingerprint_json(record)
        directory = self._directory(key)
        with SingleWriterLock(directory / ".publish.lock"):
            current = self.latest(key)["sha256"]
            path = self._safe(directory / "versions" / (digest + ".json"))
            if FS.path(path).exists():
                self.version(key, digest)  # verify immutable existing bytes
            else:
                atomic_write_json(path, record)
            if current == digest:
                return {"status": "UNCHANGED", "sha256": digest}
            if current != expected:
                conflict = {"proposed": digest, "expected": expected, "current": current}
                path = self._safe(directory / "conflicts" / (fingerprint_json(conflict) + ".json"))
                if FS.path(path).exists():
                    if read_json(path) != conflict:
                        raise ValueError("knowledge conflict record damaged")
                else:
                    atomic_write_json(path, conflict)
                return {"status": "CONFLICT", "sha256": digest, "current": current}
            atomic_write_json(self._safe(directory / "latest.json"), {"sha256": digest})
            return {"status": "PUBLISHED", "sha256": digest, "previous": current}
