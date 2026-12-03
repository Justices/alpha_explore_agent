"""Independent Optimization candidate branch lifecycle."""
import json
from pathlib import Path
from uuid import uuid4

from alpha_research.workflows.optimization.contracts import (
    OptimizationError, _now, _digest,
)


class BranchFactory:
    def __init__(self, *, state_root, records):
        self.state_root = Path(state_root).resolve()
        self.records = records

    def create(self, *, source_ref: str, objective: str, rationale: str, changes: list, effective_settings: dict):
        """Create an isolated draft. No Alpha or simulation endpoint is called."""
        source_path = Path(source_ref).resolve()
        store = self.records
        if not source_path.is_relative_to((store.root / "optimization_source").resolve()):
            raise OptimizationError("source record must belong to this state root")
        try:
            source = store.get("optimization_source", source_path.stem)
            snapshot_path = Path(source["snapshot_ref"]).resolve()
            snapshot_root = (self.state_root / "state" /
                             "research_v1_1" / "optimization" / "snapshots").resolve()
            if not snapshot_path.is_relative_to(snapshot_root):
                raise OptimizationError("source snapshot is outside this state root")
            details = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise OptimizationError("source snapshot is unreadable") from exc
        if (source.get("status") != "captured" or
                source.get("details_sha256") != _digest(details)):
            raise OptimizationError("source snapshot changed")
        if not isinstance(objective, str) or not objective.strip():
            raise OptimizationError("optimization objective is required")
        if not isinstance(rationale, str) or not rationale.strip():
            raise OptimizationError("candidate rationale is required")
        if not isinstance(changes, list) or not changes:
            raise OptimizationError("candidate needs a described change")
        if not isinstance(effective_settings, dict):
            raise OptimizationError("effective settings are required")
        for key in ("region", "delay", "universe"):
            source_value = details["settings"].get(key)
            if effective_settings.get(key) != source_value:
                raise OptimizationError(f"candidate {key} differs from the source Alpha")
        branch = {
            "schema_version": 1, "branch_id": uuid4().hex,
            "workflow": "optimization",
            "source_id": source["source_id"],
            "source_alpha_id": source["alpha_id"],
            "source_snapshot_ref": str(snapshot_path),
            "source_snapshot_sha256": source["details_sha256"],
            "source_properties_sha256": source["source_properties_sha256"],
            "source_type": source["source_type"],
            "objective": objective, "rationale": rationale,
            "changes": changes, "effective_settings": effective_settings,
            "prereg_ref": None, "simulation_intent_ref": None,
            "receipt_ref": None, "audit_ref": None,
            "simulation_invoked": False, "alpha_submission_invoked": False,
            "status": "draft", "created_at": _now(), "updated_at": _now()}
        path = store.put("candidate_branch", branch)
        return {"branch_id": branch["branch_id"], "branch_ref": str(path),
                "source_alpha_id": source["alpha_id"], "status": "draft"}
