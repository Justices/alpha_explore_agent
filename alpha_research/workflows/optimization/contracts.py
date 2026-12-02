"""Shared contracts and deterministic helpers for Alpha optimization."""
import hashlib
import json
from datetime import datetime, timezone

from alpha_research.expressions.validator import Parser, ParseError, NON_FIELD_IDENTS, walk
from alpha_research.simulation.matching import SETTING_KEYS

def _emit(execution_context, event_type, **payload):
    callback = (execution_context or {}).get("emit_event")
    if isinstance(payload.get("run_id"), str):
        payload.setdefault("research_id", "optimization:" + payload["run_id"])
    if callable(callback):
        callback(event_type, payload)


class OptimizationError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _code(value):
    return value.get("code") if isinstance(value, dict) else value


def _source_properties(details):
    """Only immutable Alpha definition fields, excluding changing performance metrics."""
    family = str(details.get("type") or "").upper()
    settings = details.get("settings") if isinstance(details.get("settings"), dict) else {}
    if family == "REGULAR":
        definition = {"regular": _code(details.get("regular"))}
    else:
        block = details.get("super") if isinstance(details.get("super"), dict) else {}
        definition = {
            "selection": _code(details.get("selection") or block.get("selection")),
            "combo": _code(details.get("combo") or block.get("combo")),
        }
    return {"id": details.get("id"), "type": family,
            "settings": settings, **definition}


def _source_properties_digest(details):
    return _digest(_source_properties(details))


def _prior_optimization_findings(store, source_info, *, limit=5):
    """Return bounded outcomes for the same immutable source definition only."""
    if type(limit) is not int or limit < 1:
        raise OptimizationError("optimization feedback limit must be positive")
    source_alpha_id = source_info.get("alpha_id")
    source_digest = source_info.get("source_properties_sha256")
    if not isinstance(source_alpha_id, str) or not isinstance(source_digest, str):
        raise OptimizationError("optimization feedback requires a verified source identity")
    rows = [
        row for row in store.list("candidate_branch")
        if row.get("source_alpha_id") == source_alpha_id
        and row.get("source_properties_sha256") == source_digest
    ]
    rows.sort(key=lambda row: (row.get("updated_at", ""), row.get("created_at", "")),
              reverse=True)
    findings = []
    for row in rows[:limit]:
        candidate = {}
        if isinstance(row.get("candidate_id"), str):
            try:
                candidate = store.get("candidate", row["candidate_id"])
            except (FileNotFoundError, ValueError):
                candidate = {}
        findings.append({
            "branch_id": row["branch_id"],
            "objective": row.get("objective"),
            "rationale": row.get("rationale"),
            "changes": row.get("changes", []),
            "status": row.get("status"),
            "candidate_status": row.get("candidate_status"),
            "preferred_status": row.get("preferred_status"),
            "proposal_sha256": row.get("proposal_sha256"),
            "candidate_definition_sha256": row.get("candidate_definition_sha256"),
            "failures": candidate.get("failures", []),
            "pending": candidate.get("pending", []),
            "metrics": candidate.get("metrics", {}),
            "receipt_ref": row.get("receipt_ref"),
            "audit_ref": row.get("audit_ref"),
        })
    return findings


def _put_advanced(store, record):
    """Persist a branch transition with a strictly increasing timestamp."""
    previous = store.get("candidate_branch", record["branch_id"])
    prior = previous["updated_at"]
    now = datetime.now(timezone.utc)
    last = datetime.fromisoformat(prior)
    if now <= last:
        from datetime import timedelta
        now = last + timedelta(microseconds=1)
    record["updated_at"] = now.isoformat()
    return store.put("candidate_branch", record, expected_updated_at=prior)



def _fields(expression):
    try:
        return sorted({node.value for node, _ in walk(Parser(expression).parse())
                       if node.kind == "ident" and node.value not in NON_FIELD_IDENTS})
    except ParseError as exc:
        raise OptimizationError("source or candidate expression cannot be parsed") from exc


def _effective_settings(details):
    inverse = {value: key for key, value in SETTING_KEYS.items()}
    return {inverse.get(key, key): value for key, value in details["settings"].items()}


def _source_dataset(gateway, settings, source_fields, expected_dataset=None):
    scope = {key: settings[key] for key in
             ("instrument_type", "region", "delay", "universe")}
    datasets = gateway.call("get_datasets", **scope)
    if not isinstance(datasets, list):
        raise OptimizationError("exact-scope Dataset catalog is unavailable")
    matches = []
    for row in datasets:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        dataset_id = row["id"]
        if expected_dataset is not None and dataset_id != expected_dataset:
            continue
        fields = gateway.call("get_datafields", dataset_id=dataset_id, **scope)
        if not isinstance(fields, list):
            raise OptimizationError("exact-scope field catalog is unavailable")
        ids = {field.get("id") for field in fields if isinstance(field, dict)}
        if set(source_fields) <= ids:
            matches.append((dataset_id, fields))
    if len(matches) != 1:
        raise OptimizationError("source Dataset cannot be uniquely verified")
    return matches[0]


