"""Immutable source Alpha inspection and snapshot capture."""
from pathlib import Path
from uuid import uuid4

from alpha_research.state.store import atomic_write_json
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.optimization.contracts import (
    OptimizationError, _now, _digest, _code, _source_properties_digest,
)


def prepare_source(gateway, state_root: Path, *, alpha_id: str,
                   objective: str | None = None, region: str | None = None):
    """Capture current platform details without changing the source Alpha."""
    if not isinstance(alpha_id, str) or not alpha_id.strip():
        raise OptimizationError("Alpha ID is required")
    details = gateway.call("get_alpha_details", alpha_id=alpha_id)
    if not isinstance(details, dict) or details.get("id") != alpha_id:
        raise OptimizationError("source Alpha details are unavailable")
    family = str(details.get("type") or "").upper()
    if family not in ("REGULAR", "SUPER"):
        raise OptimizationError("source Alpha family is unresolved")
    settings = details.get("settings")
    if not isinstance(settings, dict):
        raise OptimizationError("source Alpha settings are unavailable")
    source_region = settings.get("region")
    if not isinstance(source_region, str) or not source_region:
        raise OptimizationError("source Alpha Region is unresolved")
    if region is not None and region != source_region:
        raise OptimizationError("requested Region conflicts with source Alpha")
    if family == "REGULAR":
        expression = details.get("regular")
        if not isinstance(_code(expression), str) or not _code(expression).strip():
            raise OptimizationError("Regular source expression is unavailable")
    else:
        super_details = details.get("super") if isinstance(details.get("super"), dict) else {}
        selection = _code(details.get("selection") or super_details.get("selection"))
        combo = _code(details.get("combo") or super_details.get("combo"))
        if not isinstance(selection, str) or not selection.strip() or not isinstance(combo, str) or not combo.strip():
            raise OptimizationError("Super source expressions are unavailable")
    source_id = uuid4().hex
    observed_at = _now()
    root = Path(state_root).resolve() / "state" / "research_v1_1" / "optimization"
    snapshot_path = root / "snapshots" / f"{source_id}.json"
    atomic_write_json(snapshot_path, details)
    captured = {
        "schema_version": 1, "source_id": source_id,
        "alpha_id": alpha_id, "source_type": family.lower(),
        "region": source_region, "objective": objective,
        "snapshot_ref": str(snapshot_path), "details_sha256": _digest(details),
        "source_properties_sha256": _source_properties_digest(details),
        "observed_at": observed_at, "status": "captured",
        "created_at": observed_at, "updated_at": observed_at}
    path = ResearchRecordStore(state_root).put("optimization_source", captured)
    return {"source_id": captured["source_id"], "source_type": captured["source_type"],
            "alpha_id": alpha_id, "region": source_region,
            "source_ref": str(path), "snapshot_ref": str(snapshot_path),
            "details_sha256": captured["details_sha256"],
            "source_properties_sha256": captured["source_properties_sha256"]}


