import re

from contextlib import contextmanager

from contextvars import ContextVar

from datetime import datetime

_ACTIVE_EVIDENCE_ORIGIN = ContextVar("active_research_evidence_origin", default=None)

@contextmanager
def offline_mock_record_scope():
    token = _ACTIVE_EVIDENCE_ORIGIN.set("OFFLINE_DOMAIN_MOCK")
    try:
        yield
    finally:
        _ACTIVE_EVIDENCE_ORIGIN.reset(token)

SCHEMA_VERSIONS = {
    "campaign": 2,
    "dataset_subtask": 1,
    "combination": 1,
    "optimization_source": 1,
    "optimization_run": 1,
    "candidate_branch": 1,
    "super_run": 1,
    "candidate": 1,
    "preferred": 1,
}

ID_PATTERN = re.compile(r"[0-9a-f]{16,64}\Z")

IMMUTABLE_FIELDS = {
    "campaign": ("campaign_id", "workflow", "request", "created_at"),
    "dataset_subtask": ("subtask_id", "campaign_id", "dataset_id", "created_at"),
    "combination": (
        "combination_id",
        "subtask_id",
        "effective_settings",
        "support_evidence_ref",
        "created_at",
    ),
    "optimization_source": (
        "source_id",
        "alpha_id",
        "source_type",
        "snapshot_ref",
        "details_sha256",
        "source_properties_sha256",
        "region",
        "created_at",
    ),
    "candidate_branch": (
        "branch_id",
        "source_id",
        "source_alpha_id",
        "source_snapshot_ref",
        "source_snapshot_sha256",
        "source_properties_sha256",
        "source_type",
        "created_at",
    ),
    "optimization_run": (
        "run_id",
        "research_id",
        "source_id",
        "source_alpha_id",
        "source_type",
        "source_snapshot_ref",
        "source_snapshot_sha256",
        "source_properties_sha256",
        "objective",
        "effective_settings",
        "created_at",
    ),
    "super_run": ("run_id", "workflow", "region", "created_at"),
    "candidate": (
        "candidate_id",
        "alpha_id",
        "workflow",
        "source_ref",
        "candidate_ref",
        "created_at",
    ),
    "preferred": (
        "candidate_id",
        "alpha_id",
        "workflow",
        "source_ref",
        "candidate_ref",
        "created_at",
    ),
}

RECORD_IDS = {
    "campaign": "campaign_id",
    "dataset_subtask": "subtask_id",
    "combination": "combination_id",
    "optimization_source": "source_id",
    "optimization_run": "run_id",
    "candidate_branch": "branch_id",
    "super_run": "run_id",
    "candidate": "candidate_id",
    "preferred": "candidate_id",
}

def _nonempty(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")

def _id(value, field):
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"{field} must be a 16-64 character lowercase hex ID")

def _list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")

def _timestamp(value, field):
    _nonempty(value, field)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must have a timezone")

def _validate_budget(value, *, unbounded=()):
    if not isinstance(value, dict):
        raise ValueError("budget must be an object")
    for key in ("limits", "reserved", "used"):
        if not isinstance(value.get(key), dict):
            raise ValueError(f"budget.{key} must be an object")
    limits = value["limits"]
    if not limits:
        raise ValueError("budget requires at least one limit")
    if set(value["reserved"]) != set(limits) or set(value["used"]) != set(limits):
        raise ValueError("budget counters must match limits")
    for key, limit in limits.items():
        if not isinstance(key, str) or not key:
            raise ValueError("budget dimension must be named")
        reserved, used = value["reserved"][key], value["used"][key]
        if limit is None and key in unbounded:
            if any(type(n) is not int or n < 0 for n in (reserved, used)):
                raise ValueError(f"budget.{key} counters must be nonnegative integers")
            continue
        if any(
            isinstance(n, bool) or not isinstance(n, int)
            for n in (limit, reserved, used)
        ):
            raise ValueError(f"budget.{key} values must be integers")
        if limit < 1 or reserved < 0 or used < 0 or reserved + used > limit:
            raise ValueError(f"budget.{key} exceeds its limit")

def validate_record(kind: str, record: dict) -> None:
    """Reject malformed records before they can be persisted."""
    if kind not in SCHEMA_VERSIONS:
        raise ValueError(f"unknown research record kind: {kind}")
    if not isinstance(record, dict):
        raise ValueError("research record must be an object")
    version = record.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSIONS[kind]:
        raise ValueError(f"{kind} requires schema version {SCHEMA_VERSIONS[kind]}")
    _id(record.get(RECORD_IDS[kind]), RECORD_IDS[kind])
    for field in ("created_at", "updated_at"):
        _timestamp(record.get(field), field)
    _nonempty(record.get("status"), "status")

    if kind == "campaign":
        if record.get("workflow") != "regular":
            raise ValueError("campaign workflow must be regular")
        request = record.get("request")
        if not isinstance(request, dict):
            raise ValueError("campaign request must be an object")
        for field in ("objective", "region"):
            _nonempty(request.get(field), f"request.{field}")
        datasets = request.get("dataset_ids")
        if datasets is not None:
            _list(datasets, "request.dataset_ids")
            for item in datasets:
                _nonempty(item, "request.dataset_ids item")
            if not datasets or len(datasets) != len(set(datasets)):
                raise ValueError("request.dataset_ids must be unique and nonempty")
        if request.get("profile") not in ("regular", "ppa"):
            raise ValueError("request.profile must be regular or ppa")
        for field in ("category", "delay", "universe"):
            if field not in request:
                raise ValueError(f"request.{field} must be present, possibly null")
        revision = record.get("scope_revision")
        if type(revision) is not int or revision < 1:
            raise ValueError("scope_revision must be positive")
        continuous = record.get("continuous", False)
        if type(continuous) is not bool:
            raise ValueError("campaign continuous flag must be boolean")
        _validate_budget(record.get("budget"), unbounded=("batches",) if continuous else ())
        _list(record.get("dataset_subtask_ids"), "dataset_subtask_ids")
        for item in record["dataset_subtask_ids"]:
            _id(item, "dataset_subtask_id")
    elif kind == "dataset_subtask":
        _id(record.get("campaign_id"), "campaign_id")
        _nonempty(record.get("dataset_id"), "dataset_id")
        _list(record.get("combination_ids"), "combination_ids")
        for item in record["combination_ids"]:
            _id(item, "combination_id")
    elif kind == "combination":
        _id(record.get("subtask_id"), "subtask_id")
        settings = record.get("effective_settings")
        if not isinstance(settings, dict):
            raise ValueError("effective_settings must be an object")
        for field in ("region", "dataset_id", "delay", "universe"):
            if settings.get(field) is None:
                raise ValueError(f"effective_settings.{field} is required")
        _nonempty(record.get("support_evidence_ref"), "support_evidence_ref")
    elif kind == "optimization_source":
        _nonempty(record.get("alpha_id"), "alpha_id")
        if record.get("source_type") not in ("regular", "super"):
            raise ValueError("source_type must be regular or super")
        _nonempty(record.get("region"), "region")
        _nonempty(record.get("snapshot_ref"), "snapshot_ref")
    elif kind == "candidate_branch":
        _id(record.get("source_id"), "source_id")
        _nonempty(record.get("source_alpha_id"), "source_alpha_id")
        _nonempty(record.get("source_snapshot_ref"), "source_snapshot_ref")
        if record.get("source_type") not in ("regular", "super"):
            raise ValueError("source_type must be regular or super")
        _nonempty(record.get("rationale"), "rationale")
        _list(record.get("changes"), "changes")
        if not isinstance(record.get("effective_settings"), dict):
            raise ValueError("effective_settings must be an object")
    elif kind in ("candidate", "preferred"):
        _nonempty(record.get("alpha_id"), "alpha_id")
        if record.get("workflow") not in ("regular", "super", "optimization"):
            raise ValueError("workflow must be regular, super or optimization")
        _nonempty(record.get("source_ref"), "source_ref")
        _nonempty(record.get("candidate_ref"), "candidate_ref")
        _list(record.get("failures"), "failures")
        _list(record.get("pending"), "pending")
        if not isinstance(record.get("metrics"), dict) or not isinstance(
            record.get("evidence_refs"), dict
        ):
            raise ValueError("metrics and evidence_refs must be objects")
        if kind == "preferred" and record.get("status") not in (
            "PREFERRED",
            "NOT_PREFERRED",
            "PENDING_PREFERRED",
            "NOT_CANDIDATE",
        ):
            raise ValueError("invalid Preferred status")
    elif kind == "optimization_run":
        if record.get("workflow") != "optimization":
            raise ValueError("optimization run workflow must be optimization")
        for field in (
            "research_id",
            "source_alpha_id",
            "objective",
            "source_snapshot_ref",
            "source_snapshot_sha256",
            "source_properties_sha256",
        ):
            _nonempty(record.get(field), field)
        _id(record.get("source_id"), "source_id")
        _list(record.get("branch_ids"), "branch_ids")
        if not isinstance(record.get("branch_outcomes"), dict):
            raise ValueError("branch outcomes must be an object")
        if not isinstance(record.get("effective_settings"), dict):
            raise ValueError("optimization run requires locked settings")
    elif kind == "super_run":
        if record.get("workflow") != "super":
            raise ValueError("super run workflow must be super")
        _nonempty(record.get("region"), "region")
        _nonempty(record.get("objective"), "objective")
        _validate_budget(record.get("budget"))
