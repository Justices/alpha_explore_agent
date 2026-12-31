"""Attempt safety, expression guards and immutable transport evidence."""

import re
from datetime import datetime
from uuid import uuid4

from alpha_research.domain.simulation_limits import SIMULATION_TERMINAL_FAILURES
from alpha_research.domain.task_execution import TaskStorageError

from .common import Facts, Records, digest, encoded, require
from .history import history_matches, register_history, verify_sources
from .simulation_facts import members, post_binding, valid_send_marker


UNSUBMITTED = ("PREPARED", "STOPPED_BEFORE_SUBMISSION")
LOCATION = re.compile(r"/simulations/[A-Za-z0-9_-]+")
_TERMINAL = SIMULATION_TERMINAL_FAILURES | {"COMPLETE"}


def revise_unit(db: Records, unit, **changes):
    return db.intents.update(unit, **changes, revision=unit["revision"] + 1, updated_at=db.now())


def ensure_consistent(db: Facts, unit):
    ids = [a["attempt_id"] for a in db.attempts.find(unit_id=unit["unit_id"], columns=("attempt_id",))]
    if ids:
        require(not db.evidence.exists(owner_kind="submission_attempt",
                              owner_id=ids, kind="transport_conflict"))


def attempt_proofs(db: Facts, attempt):
    return db.evidence.find(owner_kind="submission_attempt", owner_id=attempt["attempt_id"])


def _unoccupied(db, expressions):
    return not db.expressions.exists(key_held=True, key_sha=[m["key_sha"] for m in expressions])


def members_available(db: Facts, run, unit, *, held, reject_duplicate=False):
    expressions = members(db, unit["unit_id"])
    require(len(expressions) == unit["member_count"] and all(m["key_held"] is held for m in expressions))
    if not held and not _unoccupied(db, expressions):
        return False
    if not history_matches(db, run["workspace_id"], expressions):
        return True
    if reject_duplicate and unit["kind"] == "regular":
        raise TaskStorageError("HISTORY_DUPLICATE")
    return False


def set_submission_keys(db: Records, unit, held):
    expressions = members(db, unit["unit_id"])
    require(len(expressions) == unit["member_count"])
    for member in expressions:
        require(member["key_held"] is not held)
        db.expressions.update(member, key_held=held)


def _unsent_document(db: Facts, attempt):
    if attempt["marker_id"] is None:
        return {
            **post_binding(db, attempt["platform_request_id"]),
            "proof": "submission_gate_v1", "outcome": "NOT_SUBMITTED",
            "submission_attempt_id": attempt["attempt_id"].replace("-", ""),
        }
    return {
        "proof": "connect_timeout_v1", "operation": "POST_SIMULATIONS", "kind": "ConnectTimeout",
        "marker": db.doc(attempt["marker_id"]), "outcome": "NOT_SUBMITTED",
    }


def verified_unsent(db: Facts, attempt, request_sha, proof_id, end):
    if not end or attempt["ack_at"] or attempt["location_path"]:
        return False
    if any(e["usage_key"] == "ack" or e["kind"] in ("transport_ack", "transport_conflict")
           for e in attempt_proofs(db, attempt)):
        return False
    proof = db.evidence.get(evidence_id=proof_id, owner_kind="submission_attempt",
                   owner_id=attempt["attempt_id"], kind="proven_unsent", source_sha=request_sha,
                   usage_key="unsent:" + attempt["launch_id"])
    if not proof or not attempt["started_at"] <= proof["observed_at"] <= end:
        return False
    doc = db.doc(proof_id)
    try:
        if datetime.fromisoformat(doc["observed_at"]) != proof["observed_at"]:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    if doc != dict(_unsent_document(db, attempt), observed_at=doc["observed_at"]) or doc["proof"] != proof["contract"]:
        return False
    if not attempt["marker_id"]:
        return (attempt["status"] in ("SUBMITTING", "PROVEN_UNSENT")
                and proof["parent_id"] == attempt["platform_request_id"])
    if proof["parent_id"] != attempt["marker_id"] or proof["bytes_sha"] == proof["canonical_sha"]:
        return False
    if not db.evidence.exists(owner_kind="submission_attempt", owner_id=attempt["attempt_id"],
                     kind="transport_observation", parent_id=attempt["marker_id"], source_sha=request_sha,
                     canonical_sha=proof["bytes_sha"]):
        return False
    marker = db.evidence.get(owner_kind="submission_attempt", owner_id=attempt["attempt_id"],
                    kind="post_started", evidence_id=attempt["marker_id"], parent_id=attempt["platform_request_id"],
                    usage_key="post:" + attempt["launch_id"], bytes_sha=proof["canonical_sha"])
    return bool(marker and marker["observed_at"] <= proof["observed_at"] and valid_send_marker(db, attempt, marker))


def record_unsent_evidence(db: Records, unit, attempt, observation):
    """A pre-send gate or the original transport's connect timeout is required."""
    now = db.now()
    doc = dict(_unsent_document(db, attempt), observed_at=now)
    body = encoded(doc)
    if observation is not None:
        db.proof("submission_attempt", attempt["attempt_id"], "transport", "transport_observation",
                 observation, attempt["marker_id"], unit["request_sha"], digest(body))
    parent = db.evidence.require(project_id=db.project_id,
                        evidence_id=attempt["marker_id"] or attempt["platform_request_id"])
    # Preserve the precise time embedded in the proof and its submission-specific retention.
    proof = db.evidence.add(evidence_id=str(uuid4()), project_id=db.project_id,
                      owner_kind="submission_attempt", owner_id=attempt["attempt_id"],
                      usage_key="unsent:" + attempt["launch_id"], kind="proven_unsent",
                      contract=doc["proof"], retention_key="submission", bytes_sha=db.blob("submission", body),
                      parent_id=parent["evidence_id"], source_sha=unit["request_sha"],
                      canonical_sha=parent["bytes_sha"], observed_at=now, provenance={})
    return proof["evidence_id"]


def _unsent_parent(db: Facts, unit):
    require(not db.expressions.exists(unit_id=unit["unit_id"], key_held=True))
    attempts = sorted(db.attempts.find(unit_id=unit["unit_id"]), key=lambda t: t["attempt_no"])
    require(attempts or unit["status"] != "OUTCOME_UNKNOWN")
    parent = unit["request_id"]
    for attempt in attempts:
        parent = attempt["settlement_id"]
        require(attempt["status"] == "PROVEN_UNSENT"
                and verified_unsent(db, attempt, unit["request_sha"], parent, attempt["settled_at"]))
    return parent


def cancel_unsubmitted(db: Records, unit, authorization, *, protocol=None):
    require(unit["intent_id"] and unit["status"] in (*UNSUBMITTED, "OUTCOME_UNKNOWN"))
    proof = db.proof("intent", unit["intent_id"], "cancel", "cancel_unsubmitted",
                     authorization, _unsent_parent(db, unit), unit["request_sha"], protocol=protocol)
    return revise_unit(db, unit, status="CANCELLED_UNSENT", reason="CANCELLED_UNSENT", close_id=proof)


def history_rejection_id(db: Facts, unit):
    """A manual cancellation never counts towards a completed generation."""
    if unit["status"] != "CANCELLED_UNSENT" or unit["kind"] != "regular":
        return None
    proof = db.evidence.get(evidence_id=unit["close_id"], project_id=db.project_id,
                   owner_kind="intent", owner_id=unit["intent_id"], usage_key="cancel",
                   kind="cancel_unsubmitted", contract="history_rejection_v1", source_sha=unit["request_sha"])
    if not proof:
        return None
    doc = db.doc(unit["close_id"])
    require(proof["parent_id"] == _unsent_parent(db, unit) and doc["unit_id"] == unit["unit_id"]
            and doc["group_sha"] == unit["group_sha"] and doc["matches"])
    run = db.runs.require(project_id=db.project_id, research_id=unit["research_id"],
                     columns=("workspace_id",))
    # Other members can enter history later. The original matches must still have the same sources.
    matches = history_matches(db, run["workspace_id"], members(db, unit["unit_id"]))
    require(all(match in matches for match in doc["matches"]))
    return unit["close_id"]


def cancel_duplicate(db: Records, run, unit, launch_id, dispatch_id):
    """Recheck the complete frozen group in the cancellation transaction, preserving any charge."""
    require(unit["kind"] == "regular" and run["workflow"] == "regular")
    if history_rejection_id(db, unit):
        return unit
    require(unit["status"] in (*UNSUBMITTED, "OUTCOME_UNKNOWN"))
    expressions = members(db, unit["unit_id"])
    require(len(expressions) == unit["member_count"] and _unoccupied(db, expressions))
    matches = history_matches(db, run["workspace_id"], expressions)
    if not matches:
        return unit
    verify_sources(db, matches)
    authorization = dict(launch_id=launch_id, dispatch_id=dispatch_id, unit_id=unit["unit_id"],
                         group_sha=unit["group_sha"], matches=matches)
    return cancel_unsubmitted(db, unit, authorization, protocol="history_rejection_v1")


def validate_diagnostic(db: Facts, unit, attempt, doc):
    """A partial failure report must identify every original member, including gaps."""
    require(set(doc) == {"location", "parent_response", "children", "missing_members"})
    require(attempt["location_path"] == doc["location"] and unit["member_count"] > 1)
    parent = doc["parent_response"]
    require(isinstance(parent, dict) and parent.get("status") in _TERMINAL)
    failed = parent["status"] in SIMULATION_TERMINAL_FAILURES
    expressions = members(db, unit["unit_id"])
    require(isinstance(doc["children"], list) and len(doc["children"]) == len(expressions) == unit["member_count"])
    paths, missing = {doc["location"]}, []
    for expression, entry in zip(expressions, doc["children"], strict=True):
        require(entry["member_no"] == expression["member_no"] and entry["key_sha"] == expression["key_sha"])
        error, path, row = entry["read_error"], entry["location"], entry["response"]
        require(error in (None, "NOT_READ", "INVALID_SIMULATION_LOCATION", "PENDING", "SIMULATION_DIAGNOSTIC_UNAVAILABLE"))
        require(row is None or isinstance(row, dict))
        if error in ("NOT_READ", "INVALID_SIMULATION_LOCATION"):
            require(path is None and row is None)
        else:
            require(isinstance(path, str) and LOCATION.fullmatch(path) and path not in paths)
            paths.add(path)
        if error:
            missing.append(entry["member_no"])
            require(error != "SIMULATION_DIAGNOSTIC_UNAVAILABLE" or row is None)
        else:
            require(row and row.get("status") in _TERMINAL)
        failed |= row is not None and row.get("status") in SIMULATION_TERMINAL_FAILURES
    require(failed and missing and missing == doc["missing_members"])


def validate_terminal(db: Facts, unit, attempt, doc):
    require(attempt["ack_at"] and attempt["marker_id"] and attempt["location_path"] == doc["location"])
    count, paths, observed = unit["member_count"], doc["children"], doc["members"]
    require(isinstance(observed, list) and len(observed) == count)
    require(isinstance(paths, list) and len(paths) == len(set(paths)) == (0 if count == 1 else count))
    require(doc["parent_status"] in _TERMINAL and attempt["location_path"] not in paths)
    failed = doc["parent_status"] != "COMPLETE"
    expressions = members(db, unit["unit_id"])
    require(len(expressions) == count)
    for expression, child, path in zip(expressions, observed, paths or [attempt["location_path"]], strict=True):
        status = child["status"]
        require(status in _TERMINAL and LOCATION.fullmatch(path))
        require(count != 1 or status == doc["parent_status"])
        require(child == dict(member_no=expression["member_no"], key_sha=expression["key_sha"],
                              location=path, status=status, read_error=False) and child["read_error"] is False)
        failed |= status != "COMPLETE"
    require(doc["outcome"] == ("TERMINAL_FAILURE" if failed else "COMPLETE"))


def settle_attempt(db: Records, unit, attempt, outcome, proof):
    ensure_consistent(db, unit)
    require(attempt["settled_at"] is None and unit["status"] in ("POSTING", "OUTCOME_UNKNOWN"))
    end = db.now()
    require(end >= attempt["started_at"])
    if outcome == "PROVEN_UNSENT":
        require(verified_unsent(db, attempt, unit["request_sha"], proof, end))
    else:
        require(outcome in ("COMPLETE", "TERMINAL_FAILURE") and attempt["ack_at"] <= end)
    db.attempts.update(attempt, status=outcome, settled_at=end, settlement_id=proof)
    if outcome == "COMPLETE" and unit["effective_type"] == "REGULAR":
        register_history(db, unit, "PLATFORM_REGULAR", proof)
    # A failed POST can release the slot, but its submission keys stay occupied.
    if outcome in ("PROVEN_UNSENT", "COMPLETE"):
        set_submission_keys(db, unit, False)
    if outcome == "COMPLETE":
        return revise_unit(db, unit, status="RESPONSE_RECEIVED")
    return revise_unit(db, unit, status="OUTCOME_UNKNOWN") if unit["status"] == "POSTING" else unit
