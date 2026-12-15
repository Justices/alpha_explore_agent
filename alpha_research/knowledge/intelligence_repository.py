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

    def history(self, key, *, offset=0, limit=25):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("invalid knowledge history pagination")
        directory = self._directory(key)
        try:
            current = self.latest(key)["sha256"]
            pointer_status = "AVAILABLE" if current else "NOT_FOUND"
        except (OSError, ValueError, KeyError, TypeError):
            # Historical immutable versions remain inspectable. A damaged
            # current pointer must never be guessed from filename order.
            current, pointer_status = None, "UNAVAILABLE"
        versions = self._safe(directory / "versions")
        names = sorted(path.stem for path in FS.path(versions).glob("*.json"))
        items = []
        for digest in names[offset:offset + limit]:
            result = self.version(key, digest)
            record = result["record"]
            items.append({"sha256": digest, "current": digest == current,
                          "observed_at": record["evidence"]["observed_at"],
                          "catalog_sha256": record["evidence"]["sha256"],
                          "producer": record["producer"], "status": record["status"],
                          "catalog_evidence": record["evidence"]})
        end = offset + len(items)
        return {"items": items, "current": current, "pointer_status": pointer_status,
                "total": len(names),
                "next_offset": end if end < len(names) else None}

    def recover_latest(self, key, digest, *, replace_damaged=False):
        """Explicitly select a verified historical version for a lost index.

        This never infers publication order or changes a healthy pointer.
        Callers must make the selected digest and damaged state reviewable.
        """
        digest_value(digest)
        if type(replace_damaged) is not bool:
            raise ValueError("invalid index recovery intent")
        directory = self._directory(key)
        with SingleWriterLock(directory / ".publish.lock"):
            pointer = self._safe(directory / "latest.json")
            damaged = False
            try:
                current = self.latest(key)["sha256"]
            except (OSError, ValueError, KeyError, TypeError):
                current, damaged = None, True
            if current is not None or damaged and not replace_damaged:
                raise ValueError("knowledge latest index cannot be replaced without explicit damaged-index recovery")
            if self.version(key, digest)["status"] != "AVAILABLE":
                raise ValueError("selected knowledge version unavailable")
            atomic_write_json(pointer, {"sha256": digest})
            return {"status": "MANUALLY_SELECTED", "sha256": digest,
                    "replaced_damaged": damaged}

    def conflicts(self, key, *, offset=0, limit=25):
        """Read durable CAS conflicts for one exact knowledge identity."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("invalid knowledge conflict pagination")
        directory = self._directory(key)
        latest = self.latest(key)["sha256"]
        conflicts = self._safe(directory / "conflicts")
        names = sorted(path.stem for path in FS.path(conflicts).glob("*.json"))
        items = []
        for digest in names[offset:offset + limit]:
            path = self._safe(conflicts / (digest + ".json"))
            row = read_json(path)
            if not isinstance(row, dict) or set(row) != {"proposed", "expected", "current"}:
                raise ValueError("invalid knowledge conflict record")
            proposed = digest_value(row["proposed"])
            current = row["current"]
            expected = row["expected"]
            if current is not None:
                digest_value(current)
            if expected is not None:
                digest_value(expected)
            if fingerprint_json(row) != digest:
                raise ValueError("knowledge conflict checksum mismatch")
            version = self.version(key, proposed)
            if version["status"] != "AVAILABLE":
                raise ValueError("knowledge conflict proposal unavailable")
            if current is not None and self.version(key, current)["status"] != "AVAILABLE":
                raise ValueError("knowledge conflict current version unavailable")
            items.append({"sha256": digest, "proposed": proposed, "expected": expected,
                          "current_at_conflict": current, "latest": latest,
                          "proposed_is_latest": proposed == latest,
                          "catalog_evidence": version["record"]["evidence"]})
        end = offset + len(items)
        return {"items": items, "current": latest, "total": len(names),
                "next_offset": end if end < len(names) else None}

    def feedback(self, partition, kind, *, after=None, limit=8):
        """Bounded exact-scope feedback scan; no cross-account or current-state claims."""
        if kind not in {"data_feedback", "research_feedback"}:
            raise ValueError("unsupported feedback kind")
        return self._scan_partition(partition, kind, after=after, limit=limit)

    def native_feedback(self, scope, identity, *, after=None, limit=8):
        partition = {"evidence": {"kind": "native_readback", "scope": scope,
                                  "account_namespace": identity["account_namespace"], "origin": identity["origin"]}}
        return self._scan_partition(partition, "native_research_feedback", after=after, limit=limit)

    def directions(self, partition, *, after=None, limit=25):
        result = self._scan_partition(partition, "research_direction", after=after, limit=limit)
        result["items"] = [{"direction_id": row["entity_id"], "sha256": row["sha256"],
                            "status": row["status"], "direction": row["body"]} for row in result["items"]]
        return result

    def research_assets(self, partition, kind, *, after=None, limit=25):
        if kind not in {"research_method", "signal_pattern"}:
            raise ValueError("unsupported research asset kind")
        result = self._scan_partition(partition, kind, after=after, limit=limit)
        result["items"] = [{"id": row["entity_id"], "sha256": row["sha256"],
                            "status": row["status"], "asset": row["body"]} for row in result["items"]]
        return result

    def _scan_partition(self, partition, kind, *, after=None, limit=25):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("invalid direction page size")
        if after is not None:
            digest_value(after)
        template = KnowledgeKey.from_evidence(partition["evidence"], kind, "_")
        root = self._directory(template).parent
        # Bound file reads per request; unrelated targets may produce an empty
        # page with continuation. Pagination is a live scan, not a frozen index.
        names = sorted(path.name for path in FS.path(root).iterdir()
                       if path.is_dir()) if FS.path(root).is_dir() else []
        names = [name for name in names if len(name) == 64 and all(ch in "0123456789abcdef" for ch in name)
                 and (after is None or name > after)]
        items, scanned, invalid = [], 0, 0
        for name in names[:100]:
            scanned += 1
            try:
                directory = self._safe(root / name)
                pointer = read_json(self._safe(directory / "latest.json"))
                if pointer is None:
                    if FS.path(directory / "latest.json").exists():
                        raise ValueError("knowledge pointer damaged")
                    continue
                digest = digest_value(pointer["sha256"])
                record = read_json(self._safe(directory / "versions" / (digest + ".json")))
                key = KnowledgeKey(**record["key"])
                if (self._directory(key) != directory or key.kind != kind
                        or key.account_namespace != template.account_namespace or key.origin != template.origin):
                    raise ValueError("knowledge directory identity mismatch")
                checked = self.version(key, digest)
                if key.scope != template.scope or key.dataset_id != template.dataset_id:
                    continue
                items.append({"entity_id": key.entity_id, "sha256": digest,
                              "status": ("HISTORICAL" if kind == "native_research_feedback" else
                                         "AVAILABLE" if record["evidence"]["sha256"] == partition["snapshot_sha256"] else "STALE"),
                              "body": checked["record"]["body"]})
                if len(items) >= limit:
                    break
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                invalid += 1
        return {"items": items, "next_cursor": names[scanned - 1] if scanned and scanned < len(names) else None,
                "scanned": scanned, "unavailable_records": invalid, "consistency": "live_scan"}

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
