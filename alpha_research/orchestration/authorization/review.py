"""Offline-only signed approval receipt verification and single-use reservation.

An externally issued HMAC-SHA256 record proves possession of a separate
approval-verifier secret; it does NOT establish user consent or grant BRAIN
permissions. No signing function, provider, CLI, or gateway call lives here.
A future trusted approval issuer and a separately reviewed execution gate
are required before any real operation can be authorized.
"""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.contracts.proposal import inspect_execution_proposal
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError

SCHEMA_VERSION = 1
SIGNING_CONTEXT = b"alpha_research/approval-review/v1:"
KEY_ENV = "ALPHA_RESEARCH_APPROVAL_VERIFY_KEY"
_ALLOWED_OPERATIONS = ("review_execution_proposal",)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")


def _parse_instant(value):
    if not isinstance(value, str):
        raise ResearchControlError("approval timestamp must be a UTC ISO datetime")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("approval timestamp is malformed") from exc
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        raise ResearchControlError("approval timestamp must be UTC")
    return result.astimezone(timezone.utc)


def _claims(orchestrator, receipt, *, now, expected_model_profile_sha256):
    if not isinstance(receipt, dict) or set(receipt) != {"claims", "signature"}:
        raise ResearchControlError("approval receipt has invalid envelope")
    claims, signature = receipt["claims"], receipt["signature"]
    keys = {"schema_version", "approval_id", "issuer", "task_id", "workflow",
            "request_sha256", "proposal_sha256", "model_profile_sha256",
            "operation", "max_execution_attempts", "issued_at", "expires_at",}
    if not isinstance(claims, dict) or set(claims) != keys:
        raise ResearchControlError("approval claims have invalid schema")
    if (type(claims["schema_version"]) is not int or claims["schema_version"] != SCHEMA_VERSION):
        raise ResearchControlError("approval schema version not supported")
    if not isinstance(claims["approval_id"], str) or not _HEX32.fullmatch(claims["approval_id"]):
        raise ResearchControlError("approval ID is invalid")
    if not isinstance(claims["issuer"], str) or not claims["issuer"].strip():
        raise ResearchControlError("approval issuer is required")
    if claims["operation"] not in _ALLOWED_OPERATIONS:
        raise ResearchControlError("approval operation is not allowed")
    if (type(claims["max_execution_attempts"]) is not int or claims["max_execution_attempts"] != 1):
        raise ResearchControlError("approval budget is invalid")
    for name in ("request_sha256", "proposal_sha256", "model_profile_sha256"):
        if not isinstance(claims[name], str) or not _HEX64.fullmatch(claims[name]):
            raise ResearchControlError("approval identity hash is invalid")
    if not isinstance(signature, str) or not _HEX64.fullmatch(signature):
        raise ResearchControlError("approval signature format is invalid")
    if not isinstance(expected_model_profile_sha256, str) or not _HEX64.fullmatch(expected_model_profile_sha256):
        raise ResearchControlError("expected model profile hash is required")
    issued, expires = (_parse_instant(claims["issued_at"]), _parse_instant(claims["expires_at"]),
    )
    if (issued > now or expires <= now or expires <= issued or expires - issued > timedelta(minutes=30)):
        raise ResearchControlError("approval is expired, premature or excessive duration")
    proposal = inspect_execution_proposal(orchestrator, claims["task_id"])
    pinned = proposal["proposal"]
    if (claims["task_id"] != pinned["task_id"] or claims["workflow"] != pinned["workflow"]
            or claims["request_sha256"] != pinned["request_sha256"]
            or claims["proposal_sha256"] != proposal["proposal_sha256"]
            or claims["model_profile_sha256"] != expected_model_profile_sha256):
        raise ResearchControlError("approval binding does not match saved task and model profile")
    return claims, signature


def verify_review_receipt(orchestrator, receipt, *, model_profile_sha256, environ=None, now=None):
    """Only attest a signed *review* claim; NEVER grant a production call."""
    current = datetime.now(timezone.utc) if now is None else now
    if current.tzinfo is None:
        raise ResearchControlError("approval verification clock must be timezone aware")
    current = current.astimezone(timezone.utc)
    claims, signature = _claims(
        orchestrator, receipt, now=current,
        expected_model_profile_sha256=model_profile_sha256,)
    environment = os.environ if environ is None else environ
    key = environment.get(KEY_ENV)
    if not isinstance(key, str) or len(key) < 32:
        raise ResearchControlError("trusted approval verifier key is unavailable")
    actual = hmac.new(
        key.encode("utf-8"), SIGNING_CONTEXT + canonical_json_bytes(claims),
        hashlib.sha256,).hexdigest()
    if not hmac.compare_digest(actual, signature):
        raise ResearchControlError("approval signature does not verify")
    return {"approval_id": claims["approval_id"], "task_id": claims["task_id"],
            "operation": claims["operation"], "receipt_sha256": fingerprint_json(receipt),
            "verified": True, "simulation_authorized": False,
            "model_call_authorized": False, "alpha_submission_authorized": False,}


def reserve_review_receipt(orchestrator, receipt, *, model_profile_sha256, environ=None, now=None):
    """Durably consume one approval-review ID under a global process lock.

    Reservation is an audit event, not a dispatch capability. An interrupted
    write or retry is conservatively rejected; no automatic replay occurs.
    """
    info = verify_review_receipt(
        orchestrator, receipt, model_profile_sha256=model_profile_sha256,
        environ=environ, now=now,)
    root = (Path(orchestrator.state_root) / "state" / "research_v1_1" / "approval_reviews")
    path = root / (info["approval_id"] + ".json")
    task_path = root / "tasks" / (info["task_id"] + ".json")
    ledger_path = root / "reservations.json"
    try:
        with SingleWriterLock(root / "reviews.lock"):
            # Re-evaluate after acquiring lock to reject task/proposal changes.
            info = verify_review_receipt(
                orchestrator, receipt, model_profile_sha256=model_profile_sha256,
                environ=environ, now=now,)
            if ledger_path.exists():
                try:
                    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise ResearchControlError("review ledger is unreadable; manual review required") from exc
                if (not isinstance(ledger, dict) or set(ledger) !=
                        {"schema_version", "by_task", "by_approval"}
                        or type(ledger["schema_version"]) is not int
                        or ledger["schema_version"] != SCHEMA_VERSION
                        or not isinstance(ledger["by_task"], dict)
                        or not isinstance(ledger["by_approval"], dict)):
                    raise ResearchControlError("review ledger schema invalid; manual review required")
            else:
                ledger = {"schema_version": SCHEMA_VERSION,
                          "by_task": {}, "by_approval": {},}
            # Always honor older persisted projections too; existing state
            # predating this canonical ledger must remain conservatively blocked.
            if info["approval_id"] in ledger["by_approval"] or path.exists():
                raise ResearchControlError("approval review ID already consumed")
            if info["task_id"] in ledger["by_task"] or task_path.exists():
                raise ResearchControlError("task approval review already reserved")
            record = {"schema_version": SCHEMA_VERSION,
                      "status": "RESERVED_REVIEW_ONLY",
                      **info,
                      "recorded_at": datetime.now(timezone.utc).isoformat(),}
            # A SINGLE atomic state update claims both identities. Derived
            # task / approval files may be missing after a hard crash, but
            # cannot grant either identity again. Never automatically repair
            # or delete a partially projected ledger entry.
            ledger["by_task"][info["task_id"]] = info["approval_id"]
            ledger["by_approval"][info["approval_id"]] = info["task_id"]
            atomic_write_json(ledger_path, ledger)
            atomic_write_json(task_path, record)
            atomic_write_json(path, record)
            return record
    except WriterLockError as exc:
        raise ResearchControlError("approval review ledger is busy") from exc


def inspect_review_reservation(orchestrator, task_id):
    """Read-only audit of canonical reservation and derived projections.

    Returns a reconciliation hint, never an authorization decision. Missing
    projections must not cause automatic ledger replay or duplicate writes.
    """
    orchestrator.tasks.path_for(task_id)  # validate task ID without mutating state
    root = (Path(orchestrator.state_root) / "state" / "research_v1_1" / "approval_reviews")
    ledger_path = root / "reservations.json"
    task_path = root / "tasks" / (task_id + ".json")
    if not ledger_path.exists():
        return {"task_id": task_id, "status": (
            "LEGACY_UNVERIFIED" if task_path.exists() else "NOT_RESERVED"),
            "simulation_authorized": False,}
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        if (not isinstance(ledger, dict) or set(ledger) !=
                {"schema_version", "by_task", "by_approval"}
                or type(ledger["schema_version"]) is not int
                or ledger["schema_version"] != SCHEMA_VERSION
                or not isinstance(ledger["by_task"], dict)
                or not isinstance(ledger["by_approval"], dict)):
            raise ValueError("invalid canonical review ledger")
        approval_id = ledger["by_task"].get(task_id)
        if approval_id is None:
            return {"task_id": task_id, "status": (
                "LEGACY_UNVERIFIED" if task_path.exists() else "NOT_RESERVED"),
                "simulation_authorized": False,}
        if (not isinstance(approval_id, str)
                or ledger["by_approval"].get(approval_id) != task_id):
            return {"task_id": task_id, "status": "RECONCILIATION_REQUIRED",
                    "simulation_authorized": False,}
        approval_path = root / (approval_id + ".json")
        if not task_path.is_file() or not approval_path.is_file():
            return {"task_id": task_id, "status": "RECONCILIATION_REQUIRED",
                    "simulation_authorized": False,}
        task_projection = json.loads(task_path.read_text(encoding="utf-8"))
        approval_projection = json.loads(approval_path.read_text(encoding="utf-8"))
        if (task_projection != approval_projection
                or task_projection.get("status") != "RESERVED_REVIEW_ONLY"
                or task_projection.get("task_id") != task_id
                or task_projection.get("approval_id") != approval_id):
            return {"task_id": task_id, "status": "RECONCILIATION_REQUIRED",
                    "simulation_authorized": False,}
        return {"task_id": task_id, "status": "RESERVED_REVIEW_ONLY",
                "approval_id": approval_id, "simulation_authorized": False,}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"task_id": task_id, "status": "RECONCILIATION_REQUIRED",
                "simulation_authorized": False,}
