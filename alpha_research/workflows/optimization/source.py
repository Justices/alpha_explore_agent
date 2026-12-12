"""Immutable source Alpha inspection and snapshot capture."""

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.workflows.optimization.contracts import (
    OptimizationError,
    _now,
    _digest,
    _code,
    _source_properties_digest,
    _effective_settings,
    _fields,
    _source_dataset,
)
from alpha_research.domain.events import emit_execution_event


@dataclass(frozen=True)
class ResolvedOptimizationSource:
    evidence_json: str

    def materialize(self):
        return json.loads(self.evidence_json)


class SourceSnapshotService:
    def __init__(self, *, gateway, state_root, runs, diagnostic_evidence):
        self.gateway = gateway
        self.state_root = Path(state_root).resolve()
        self.runs = runs
        self.diagnostic_evidence = diagnostic_evidence

    def capture(
        self,
        *,
        binding: CaseBinding,
        alpha_id: str,
        objective: str | None = None,
        region: str | None = None,
    ):
        """Capture current platform details without changing the source Alpha."""
        if not isinstance(alpha_id, str) or not alpha_id.strip():
            raise OptimizationError("Alpha ID is required")
        gateway = PlatformCasePort(self.gateway, binding)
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
            super_details = (
                details.get("super") if isinstance(details.get("super"), dict) else {}
            )
            selection = _code(
                details.get("selection") or super_details.get("selection")
            )
            combo = _code(details.get("combo") or super_details.get("combo"))
            if (
                not isinstance(selection, str)
                or not selection.strip()
                or not isinstance(combo, str)
                or not combo.strip()
            ):
                raise OptimizationError("Super source expressions are unavailable")
        source_id = uuid4().hex
        observed_at = _now()
        root = self.state_root / "state" / "research_v1_1" / "optimization"
        snapshot_path = root / "snapshots" / f"{source_id}.json"
        captured = {
            "schema_version": 1,
            "source_id": source_id,
            "alpha_id": alpha_id,
            "source_type": family.lower(),
            "region": source_region,
            "objective": objective,
            "snapshot_ref": str(snapshot_path),
            "details_sha256": _digest(details),
            "source_properties_sha256": _source_properties_digest(details),
            "observed_at": observed_at,
            "status": "captured",
            "created_at": observed_at,
            "updated_at": observed_at,
        }
        path = self.runs.capture_source(captured, details)
        return {
            "source_id": captured["source_id"],
            "source_type": captured["source_type"],
            "alpha_id": alpha_id,
            "region": source_region,
            "source_ref": str(path),
            "snapshot_ref": str(snapshot_path),
            "details_sha256": captured["details_sha256"],
            "source_properties_sha256": captured["source_properties_sha256"],
        }

    def resolve(
        self,
        *,
        alpha_id,
        objective,
        region,
        run_id,
        research_id,
        expected_settings,
        expected_dataset,
        execution_context=None,
    ):
        binding = CaseBinding(run_id, run_id)
        gateway = PlatformCasePort(self.gateway, binding)
        source_info = self.capture(
            binding=binding, alpha_id=alpha_id, objective=objective, region=region
        )
        emit_execution_event(
            execution_context,
            "optimization.source_snapshot_captured",
            research_id=research_id,
            run_id=run_id,
            source_alpha_id=alpha_id,
            source_ref=source_info["source_ref"],
            snapshot_ref=source_info["snapshot_ref"],
            details_sha256=source_info["details_sha256"],
            source_properties_sha256=source_info["source_properties_sha256"],
        )
        _, details = self.runs.source_from_ref(source_info["source_ref"])
        settings = _effective_settings(details)
        family = source_info["source_type"]
        if expected_settings is not None and (
            family != "regular"
            or any(
                settings.get(key) != value
                for key, value in expected_settings.items()
                if key != "test_period" or key in settings
            )
        ):
            raise OptimizationError(
                "optimization source does not match the Dataset backtest settings"
            )
        if expected_settings is not None:
            # BRAIN can omit testPeriod from Alpha details. Preserve the setting
            # recorded in the original simulation receipt in that case.
            settings = {**expected_settings, **settings}
        operators = gateway.call("get_operators")
        if not isinstance(operators, list) or not operators:
            raise OptimizationError("live operator catalog is unavailable")
        dataset_id, fields, dataset_description = None, None, None
        if family == "regular":
            source_expression = _code(details["regular"])
            source_fields = _fields(source_expression)
            if not source_fields:
                raise OptimizationError("source Regular fields cannot be resolved")
            dataset_id, fields, dataset_description = _source_dataset(
                gateway, settings, source_fields, expected_dataset, include_description=True
            )
        else:
            source_expression = None
            source_fields = []
        yearly_stats = self.diagnostic_evidence.read_yearly(gateway, alpha_id)
        yearly_ref = Path(source_info["snapshot_ref"]).with_name(source_info["source_id"] + "_yearly_stats.json")
        self.runs.write_evidence(yearly_ref, {"alpha_id": alpha_id, "source": source_info, "yearly_stats": yearly_stats})
        return ResolvedOptimizationSource(
            json.dumps(
                {
                    "info": source_info,
                    "details": details,
                    "settings": settings,
                    "family": family,
                    "operators": operators,
                    "dataset_id": dataset_id,
                    "dataset_description": dataset_description,
                    "fields": fields,
                    "source_fields": source_fields,
                    "source_expression": source_expression,
                    "yearly_stats": yearly_stats,
                    "yearly_stats_ref": str(yearly_ref),
                },
                ensure_ascii=False,
                allow_nan=False,
            )
        )
