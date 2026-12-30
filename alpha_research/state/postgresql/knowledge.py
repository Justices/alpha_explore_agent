"""Scoped knowledge publication against immutable catalog evidence."""

from uuid import uuid4

from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, digest_value, predecessor_digest, proposal
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from alpha_research.state.postgresql.profiles import PlanningInputs, catalog_rows, profile_record
from .sql import knowledge as sql
from .task_session import result, task_transaction


class KnowledgeStore:
    def __init__(self, database, binding, publisher=None):
        self._reader = database
        self._binding = binding
        self._publisher = publisher

    def _check_scope(self, value):
        if (value["origin"], value["account_namespace"]) != (self._binding.origin, self._binding.account_namespace):
            raise ValueError("Knowledge belongs to another account")

    def _load(self, key, digest):
        self._check_scope(key.payload())
        with task_transaction(self._reader, readonly=True) as session:
            saved = profile_record(session, key, digest)
        if saved["status"] == "AVAILABLE":
            rec = saved["record"]
            if rec["key"] != key.payload() or fingerprint_json(rec) != saved["sha256"]:
                raise ValueError("Invalid knowledge version")
        return saved

    def latest(self, key):
        return self._load(key, None)

    def version(self, key, digest):
        return self._load(key, digest_value(digest))

    def field_sources(self, scope, dataset_id, fields):
        """Preview source identities in one read. Only generation_progress can consume a profile."""
        keys = {}
        for field in fields:
            key = KnowledgeKey(self._binding.account_namespace, self._binding.origin,
                               scope["region"], scope["delay"], scope["universe"],
                               dataset_id, "field_semantics", field["id"])
            keys[fingerprint_json(key.payload())] = field["id"]
        with task_transaction(self._reader, readonly=True) as session:
            sources = result(session, sql.FIELD_PROFILE_SOURCES, list(keys))
        return {keys[key]: {"evidence": source} for key, source in sources.items()}

    def verified(self, evidence):
        self._check_scope(evidence)
        with task_transaction(self._reader, readonly=True) as session:
            rows = catalog_rows(session, evidence)
        if evidence.get("category_id"):
            from alpha_research.domain.catalog import dataset_category
            rows = [r for r in rows if dataset_category(r.get("category")) == evidence["category_id"]]
        return rows

    def publish(self, key, record, *, expected):
        if self._publisher is None:
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        self._check_scope(key.payload())
        if expected is not None:
            predecessor_digest(expected)
            if isinstance(expected, dict):
                expected = canonical_json_text(expected)
        if record != proposal(key, record["evidence"], record["body"], record["producer"]):
            raise ValueError("Invalid proposal")
        with task_transaction(self._publisher) as session:
            inputs = PlanningInputs(session, self._binding, uuid4().hex)
            view = inputs.fields(key.scope, key.dataset_id) if key.dataset_id else inputs.current(key.scope)
            if view["snapshot_sha256"] != record["evidence"]["sha256"]:
                raise CatalogVersionChanged("目录已经更新")
            return result(session, sql.PUBLISH_KNOWLEDGE,
                          next(iter(inputs.refs.values())), fingerprint_json(key.payload()),
                          canonical_json_bytes(record), expected)

    def history(self, key, *, offset=0, limit=25):
        return self._page(key, False, offset, limit)

    def conflicts(self, key, *, offset=0, limit=25):
        return self._page(key, True, offset, limit)

    def _page(self, key, conflicts, offset, limit):
        if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 50 or offset < 0:
            raise ValueError("Invalid knowledge page")
        self._check_scope(key.payload())
        with task_transaction(self._reader, readonly=True) as session:
            page = result(session, sql.KNOWLEDGE_HISTORY,
                          fingerprint_json(key.payload()), conflicts, offset, limit)
        current = page["current"]
        for item in page["items"]:
            record = item.pop("record")
            evidence = record["evidence"]
            item.update(catalog_evidence=evidence, observed_at=evidence["observed_at"],
                        catalog_sha256=evidence["sha256"], producer=record["producer"],
                        status=record["status"], current=current == item["sha256"])
            if conflicts:
                item.update(proposed=item["sha256"], current_at_conflict=item["previous"], latest=current,
                            proposed_is_latest=item["current"])
        end = offset + len(page["items"])
        return dict(page, next_offset=end if end < page["total"] else None,
                    pointer_status="AVAILABLE" if current else "NOT_FOUND")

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
            raise ValueError("Invalid knowledge page size")
        if after is not None:
            digest_value(after)
        evidence = partition["evidence"]
        self._check_scope(evidence)
        params = dict(evidence["scope"], dataset_id=evidence.get("dataset_id"), kind=kind)
        with task_transaction(self._reader, readonly=True) as session:
            rows = result(session, sql.KNOWLEDGE_SCAN,
                          canonical_json_text(params), after, limit+1)
        items = [{"entity_id": row["entity_id"], "sha256": row["profile_sha"], "body": row["content"],
                  "status": ("HISTORICAL" if kind == "native_research_feedback" else
                             "AVAILABLE" if row["bytes_sha"] == partition["snapshot_sha256"] else "STALE")}
                 for row in rows[:limit]]
        return {"items": items, "next_cursor": rows[limit-1]["key_sha"] if len(rows) > limit else None,
                "scanned": len(items), "unavailable_records": 0, "consistency": "live_scan"}
