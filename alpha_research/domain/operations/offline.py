"""Immutable, sequential checkpoints for the explicitly offline service."""

import json
from uuid import uuid4

from alpha_research.state.sealed import seal_state
from .common import digest, require


def offline_checkpoint(db, run_key, expected=None, raw=None):
    require(run_key and run_key.strip() and db.exists("project")
            and db.exists("platform_account", source_type=("OFFLINE_DOMAIN_MOCK", "SYNTHETIC")), "42501")
    stream = dict(stream_kind="offline_cycle", stream_id=db.project_id + ":" + run_key)
    head = max(db.rows("research_event", **stream), key=lambda x: x["seq"], default=None)
    prior = db.doc(head["proof_id"]) if head else None
    require(head is None or prior is not None)
    if raw is None:
        return {"state": prior}
    require(expected == (prior or {}).get("state_sha256"), "40001")
    state = json.loads(raw)
    require(state["request"]["research_id"] == run_key and state["mode"] == "offline_mock"
            and seal_state(dict(state)) == state)
    seq = head["seq"]+1 if head else 1
    proof = db.proof("offline_cycle", run_key, f"checkpoint:{seq}", "offline_checkpoint", raw)
    previous = head["event_sha"] if head else None
    db.insert("research_event", **stream, seq=seq, kind="checkpoint", event_id=str(uuid4()), proof_id=proof,
              occurred_at=db.now(), previous_sha=previous, event_sha=digest((previous or "").encode()+raw),
              details={"status": state.get("status")})
    return {"sequence": seq}
