"""Evidence identity and provenance for immutable research records."""

import json
from uuid import uuid4

from .common import encoded, require


def issue(db, owner_type, ref, purpose, proof_kind, body, parent=None, source_digest=None, canonical=None,
          protocol=None, metadata=None, definition=None, scope=None):
    raw = body if isinstance(body, bytes) else encoded(body)
    require(isinstance(json.loads(raw), dict))
    if proof_kind == "brain_occupancy_check":
        require(owner_type == "platform_account" and str(ref) == db.account_id)
    retention = "execution:" + db.project_id
    body_sha = db.blob(retention, raw)
    labels = {name: (scope or {}).get(name) for name in ("instrument_type", "region", "delay", "universe", "dataset_id")}
    return db.insert(
        "research_evidence", evidence_id=str(uuid4()), project_id=db.project_id, owner_kind=owner_type,
        owner_id=str(ref), usage_key=purpose, kind=proof_kind, contract=protocol or proof_kind + "_v1",
        retention_key=retention, bytes_sha=body_sha, parent_id=parent, source_sha=source_digest,
        observed_at=db.now(), provenance={**(metadata or {}), "issuer": "task_service_v1"},
        canonical_sha=canonical, definition_sha=definition, **labels,
    )["evidence_id"]
