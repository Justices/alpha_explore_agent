"""Explicit, immutable identity and values for a recorded research decision."""

from dataclasses import dataclass, replace
import json
import hashlib
from pathlib import Path
import re
from uuid import uuid4


# Versioned task input limits, including the knowledge pack. These bound bytes,
# not provider billing or subscription quota. Never silently truncate evidence.
CONTEXT_BYTE_LIMITS = {
    "discover_data_taxonomy": 65536,
    "discover_data_taxonomy_v2": 65536,
    "discover_research_directions_v2": 65536,
    "discover_field_semantics_v1": 16384,
    "discover_dataset_semantics_v1": 16384,
    "discover_dataset_semantics_v2": 65536,
    "discover_family_semantics_v1": 65536,
    "discover_field_semantics_v2": 65536,
    "discover_research_patterns_v1": 65536,
    "discover_research_directions": 65536,
    "diagnose_failures": 65536,
    "attribute_results": 65536,
    "optimize_alpha": 131072,
}


@dataclass(frozen=True)
class DecisionIdentity:
    research_id: str
    session_id: str
    batch_dir: Path | None = None
    campaign_dataset_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.research_id, str) or not self.research_id.strip():
            raise ValueError("a decision requires a research identity")
        if not isinstance(self.session_id, str) or not re.fullmatch(
            r"[0-9a-f]{32}", self.session_id
        ):
            raise ValueError("model session ID must be a 32-character lowercase hex ID")
        if self.batch_dir is not None and not isinstance(self.batch_dir, Path):
            raise ValueError("decision batch binding must be a Path")

    @classmethod
    def create(cls, session_id=None, *, research_id=None, batch_dir=None):
        selected = uuid4().hex if session_id is None else session_id
        return cls(
            research_id or selected,
            selected,
            Path(batch_dir).resolve() if batch_dir is not None else None,
        )

    def for_batch(self, batch_dir):
        return replace(self, batch_dir=Path(batch_dir).resolve())

    @classmethod
    def for_research(cls, research_id, *, batch_dir=None, dataset_id=None):
        if not isinstance(research_id, str) or not research_id.strip():
            raise ValueError("a decision requires a research identity")
        session_id = hashlib.sha256(
            ("research-model:" + research_id).encode("utf-8")
        ).hexdigest()[:32]
        identity = cls.create(session_id, research_id=research_id, batch_dir=batch_dir)
        if dataset_id and re.fullmatch(r"regular:campaign:[0-9a-f]{32}", research_id):
            return replace(identity, campaign_dataset_id=dataset_id)
        return identity


@dataclass(frozen=True)
class DecisionRequest:
    identity: DecisionIdentity
    task: str
    context_json: str
    knowledge_pack_ref: str | None = None

    @classmethod
    def create(cls, task, context, *, identity, knowledge_pack_ref=None):
        if (
            not isinstance(identity, DecisionIdentity)
            or not isinstance(task, str)
            or not task
        ):
            raise ValueError("decision invocation requires an identity and task")
        if not isinstance(context, dict):
            raise ValueError("decision context must be an object")
        context_json = json.dumps(context, ensure_ascii=False, allow_nan=False)
        limit = CONTEXT_BYTE_LIMITS.get(task)
        if limit is not None and len(context_json.encode("utf-8")) > limit:
            raise ValueError(f"{task} context exceeds {limit}-byte limit; narrow evidence before a new decision")
        return cls(
            identity,
            task,
            context_json,
            knowledge_pack_ref,
        )

    @property
    def context(self):
        return json.loads(self.context_json)


@dataclass(frozen=True)
class DecisionResult:
    identity: DecisionIdentity
    call_id: str
    decision_json: str
    replayed: bool = False

    @classmethod
    def create(cls, identity, call_id, decision, *, replayed=False):
        return cls(
            identity,
            call_id,
            json.dumps(decision, ensure_ascii=False, allow_nan=False),
            replayed,
        )

    @property
    def decision(self):
        return json.loads(self.decision_json)
