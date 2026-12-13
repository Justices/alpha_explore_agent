"""Shared immutable-by-content knowledge contracts; no infrastructure imports."""
from dataclasses import dataclass
from typing import Protocol
from datetime import datetime
import re
from alpha_research.state.fingerprint import fingerprint_json

DIGEST = re.compile(r"[0-9a-f]{64}")
KINDS = frozenset({"dataset_taxonomy", "research_direction"})


def text_value(value, maximum=512):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("invalid knowledge text")
    return value


def digest_value(value):
    if not isinstance(value, str) or DIGEST.fullmatch(value) is None:
        raise ValueError("invalid evidence digest")
    return value


@dataclass(frozen=True)
class KnowledgeKey:
    account_namespace: str
    origin: str
    region: str
    delay: int
    universe: str
    dataset_id: str
    kind: str
    entity_id: str

    def __post_init__(self):
        digest_value(self.account_namespace)
        text_value(self.origin)
        for value in (self.region, self.universe, self.dataset_id):
            if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]+", value) is None:
                raise ValueError("invalid knowledge scope")
        if type(self.delay) is not int or self.delay not in (0, 1) or self.kind not in KINDS:
            raise ValueError("invalid knowledge scope or kind")
        text_value(self.entity_id, 120)

    @property
    def scope(self):
        return {"region": self.region, "delay": self.delay, "universe": self.universe}

    def payload(self):
        return {**self.scope, "account_namespace": self.account_namespace, "origin": self.origin,
                "dataset_id": self.dataset_id, "kind": self.kind, "entity_id": self.entity_id}

    @classmethod
    def from_evidence(cls, evidence, kind, entity_id):
        if evidence.get("kind") != "field_catalog":
            raise ValueError("verified field catalog evidence required")
        return cls(evidence["account_namespace"], evidence["origin"], **evidence["scope"],
                   dataset_id=evidence["dataset_id"], kind=kind, entity_id=entity_id)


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
    record = {"schema_version": 1, "key": key.payload(),
              "evidence": dict(evidence), "evidence_kind": "SEMANTIC_INFERRED",
              "status": "PROPOSED", "producer": producer, "body": body}
    fingerprint_json(record)  # reject non-finite/non-serializable data
    return record


class KnowledgeReader(Protocol):
    def latest(self, key: KnowledgeKey) -> dict: ...
    def version(self, key: KnowledgeKey, digest: str) -> dict: ...


class EvidencePublisher(Protocol):
    def publish(self, key: KnowledgeKey, record: dict, *, expected: str | None) -> dict: ...


class RetainedFieldDirectory(Protocol):
    def field_partition(self, *, region, delay, universe, dataset_id,
                        refresh=False, retain=False) -> dict: ...
