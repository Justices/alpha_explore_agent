"""Shared immutable-by-content knowledge contracts; no infrastructure imports."""
from dataclasses import dataclass
from typing import Protocol
from datetime import datetime
import re
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.domain.profile_semantic_schema import validate_semantic_body, CONTRACT

DIGEST = re.compile(r"[0-9a-f]{64}")
KINDS = frozenset({"category_taxonomy", "scope_dataset_taxonomy", "dataset_taxonomy", "dataset_semantics", "research_direction",
                   "field_semantics", "field_family_semantics", "research_method", "signal_pattern",
                   "research_directions", "research_patterns", "data_feedback", "research_feedback", "native_research_feedback"})


def text_value(value, maximum=512):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("invalid knowledge text")
    return value


def digest_value(value):
    if not isinstance(value, str) or DIGEST.fullmatch(value) is None:
        raise ValueError("invalid evidence digest")
    return value


def predecessor_digest(expected):
    """A publication number identifies a particular occurrence of a previously published body."""
    if isinstance(expected, dict):
        if (set(expected) != {"sha256", "publication_no"} or type(expected["publication_no"]) is not int
                or expected["publication_no"] < 1):
            raise ValueError("invalid publication predecessor")
        return digest_value(expected["sha256"])
    return digest_value(expected)


@dataclass(frozen=True)
class KnowledgeKey:
    account_namespace: str
    origin: str
    region: str
    delay: int
    universe: str
    dataset_id: str | None
    kind: str
    entity_id: str
    category_id: str | None = None

    def __post_init__(self):
        digest_value(self.account_namespace)
        text_value(self.origin)
        if self.kind == "scope_dataset_taxonomy":
            if self.dataset_id is not None or self.category_id is not None or self.entity_id != "default":
                raise ValueError("scope Dataset taxonomy target required")
            target = self.region
        elif self.kind == "category_taxonomy":
            if self.dataset_id is not None or self.category_id is None:
                raise ValueError("category knowledge target required")
            target = self.category_id
        elif self.kind == "native_research_feedback":
            if self.category_id is not None or self.dataset_id is not None:
                raise ValueError("native feedback is scope-bound, not dataset-bound")
            target = self.region
        else:
            if self.category_id is not None or self.dataset_id is None:
                raise ValueError("dataset knowledge target required")
            target = self.dataset_id
        for value in (self.region, self.universe, target):
            if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]+", value) is None:
                raise ValueError("invalid knowledge scope")
        if type(self.delay) is not int or self.delay not in (0, 1) or self.kind not in KINDS:
            raise ValueError("invalid knowledge scope or kind")
        text_value(self.entity_id, 120)

    @property
    def scope(self):
        return {"region": self.region, "delay": self.delay, "universe": self.universe}

    def payload(self):
        result = {**self.scope, "account_namespace": self.account_namespace, "origin": self.origin,
                  "dataset_id": self.dataset_id, "kind": self.kind, "entity_id": self.entity_id}
        if self.category_id is not None:
            result["category_id"] = self.category_id
        return result

    @classmethod
    def from_evidence(cls, evidence, kind, entity_id):
        if kind == "native_research_feedback":
            if evidence.get("kind") != "native_readback":
                raise ValueError("verified native readback required")
            return cls(evidence["account_namespace"], evidence["origin"], **evidence["scope"],
                       dataset_id=None, kind=kind, entity_id=entity_id)
        category = kind == "category_taxonomy"
        dataset_object = kind == "dataset_semantics" and evidence.get("kind") == "dataset_scope_catalog"
        scope_datasets = kind == "scope_dataset_taxonomy" or dataset_object
        required = "dataset_scope_catalog" if scope_datasets else "dataset_catalog" if category else "field_catalog"
        if evidence.get("kind") != required:
            raise ValueError("verified platform catalog evidence required")
        if scope_datasets and (evidence.get("dataset_id") is not None or evidence.get("category_id") is not None):
            raise ValueError("scope Dataset evidence cannot restrict membership")
        return cls(evidence["account_namespace"], evidence["origin"], **evidence["scope"],
                   dataset_id=entity_id if dataset_object else None if category or scope_datasets else evidence["dataset_id"], kind=kind,
                   entity_id=entity_id, category_id=evidence["category_id"] if category else None)


def proposal(key, evidence, body, producer):
    """Only inferred proposals are supported by this initial publication path."""
    if KnowledgeKey.from_evidence(evidence, key.kind, key.entity_id) != key:
        raise ValueError("knowledge evidence identity mismatch")
    if evidence.get("retained") is not True:
        raise ValueError("immutable platform evidence required")
    digest_value(evidence["sha256"])
    stamp = datetime.fromisoformat(evidence["observed_at"])
    if stamp.utcoffset() is None:
        raise ValueError("evidence timestamp must include timezone")
    text_value(producer, 120)
    if not isinstance(body, dict):
        raise ValueError("invalid knowledge body")
    if (body.get("contract") == CONTRACT or key.kind == "field_family_semantics"
            or key.kind == "field_semantics" and ("entity_type" in body or "evaluation" in body)
            or key.kind == "dataset_semantics" and evidence["kind"] == "dataset_scope_catalog"):
        validate_semantic_body(key, evidence, body)
    record = {"schema_version": 1, "key": key.payload(),
              "evidence": dict(evidence), "evidence_kind": "SEMANTIC_INFERRED",
              "status": "PROPOSED", "producer": producer, "body": body}
    fingerprint_json(record)  # reject non-finite/non-serializable data
    return record


class KnowledgeReader(Protocol):
    def latest(self, key: KnowledgeKey) -> dict: ...


class KnowledgeVersionReader(Protocol):
    def version(self, key: KnowledgeKey, digest: str) -> dict: ...


class EvidencePublisher(Protocol):
    def publish(self, key: KnowledgeKey, record: dict, *, expected: str | dict | None) -> dict: ...


class RetainedFieldDirectory(Protocol):
    def field_partition(self, *, region, delay, universe, dataset_id,
                        refresh=False, retain=False) -> dict: ...


class RetainedCategoryDirectory(Protocol):
    def category_partition(self, *, region, delay, universe, category_id,
                           refresh=False, retain=False) -> dict: ...
