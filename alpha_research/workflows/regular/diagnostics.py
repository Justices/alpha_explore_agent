"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import platform_settings
import hashlib
import re
import json
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.integrations.model.prompts import FIELD_EVIDENCE_KEYS
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.events import _emit_execution_event


class DiagnosticService:
    def __init__(self, *, gateway, simulation, simulation_cache):
        self.gateway = gateway
        self.simulation = simulation
        self.simulation_cache = simulation_cache

    def collect(
        self,
        *,
        probes,
        probe_results,
        scope,
        dataset_id,
        batch_dir,
        platform_case_key,
        platform_run_id,
        execution_context,
        core_fields,
        field_rows,
        catalog,
        required_dimensions,
    ):
        identity = BatchRepository.decision_identity(batch_dir)
        if probes and len(probe_results) < len(probes):
            probe_settings = platform_settings(scope, probe=True)
            self.gateway.call("validate_simulation_settings", settings=probe_settings)
            if len(probe_results) % 8:
                raise ResearchError("recovered diagnostic prefix is incomplete")
            self.simulation_cache.ensure_uncached(
                [probe["expression"] for probe in probes[len(probe_results) :]],
                dataset_id,
                scope,
                probe_settings,
                batch_dir,
                label="diagnostic probes",
            )
            for offset in range(len(probe_results), len(probes), 8):
                group = probes[offset : offset + 8]
                expressions = [probe["expression"] for probe in group]
                label = f"probe_{offset // 8 + 1}"
                runner_ref = {
                    "case_key": platform_case_key,
                    "run_id": platform_run_id,
                    "batch_id": batch_dir.name,
                    "label": label,
                }
                if not runner_ref["case_key"] or not runner_ref["run_id"]:
                    raise ResearchError(
                        "diagnostic batch lacks its local platform case reference"
                    )
                simulation_variants = [
                    {
                        "name": f"probe_{offset + index + 1}",
                        "expression": probe["expression"],
                        "dataset": dataset_id,
                        "research": probe["research"],
                    }
                    for index, probe in enumerate(group)
                ]
                atomic_write_json(
                    batch_dir / f"{label}_intent.json",
                    {
                        "status": "PREPARED",
                        "expressions": expressions,
                        "settings": platform_settings(scope, probe=True),
                        "runner": runner_ref,
                    },
                )
                _emit_execution_event(
                    execution_context,
                    "regular.probe_simulation_intent_prepared",
                    research_id=identity.research_id,
                    dataset_id=dataset_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                    simulation_intent_ref=str(batch_dir / f"{label}_intent.json"),
                    expression_count=len(expressions),
                )
                _emit_execution_event(
                    execution_context,
                    "regular.probe_simulation_posting",
                    research_id=identity.research_id,
                    dataset_id=dataset_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                )
                try:
                    raw_probe = self.simulation.submit(
                        simulation_variants,
                        platform_settings(scope, probe=True),
                        dataset_id,
                        batch_dir,
                        label,
                    )
                except Exception as exc:
                    _emit_execution_event(
                        execution_context,
                        "regular.probe_simulation_outcome_unknown",
                        research_id=identity.research_id,
                        dataset_id=dataset_id,
                        batch_ref=str(batch_dir),
                        probe_batch=label,
                        exception_type=type(exc).__name__,
                        simulation_intent_ref=str(batch_dir / f"{label}_intent.json"),
                    )
                    raise
                atomic_write_json(batch_dir / f"{label}_raw.json", raw_probe)
                probe_response_sha256 = hashlib.sha256(
                    json.dumps(
                        raw_probe,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                _emit_execution_event(
                    execution_context,
                    "regular.probe_simulation_response_received",
                    research_id=identity.research_id,
                    dataset_id=dataset_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                    response_ref=str(batch_dir / f"{label}_raw.json"),
                    response_sha256=probe_response_sha256,
                )
                if not isinstance(raw_probe, dict) or raw_probe.get("error"):
                    raise ResearchError(
                        "diagnostic simulation unresolved; do not resubmit"
                    )
                rows = raw_probe.get("alpha_results") or []
                if len(group) == 1 and raw_probe.get("alpha_id"):
                    rows = [raw_probe]
                if len(rows) != len(group):
                    raise ResearchError(
                        "diagnostic children unresolved; do not resubmit"
                    )
                alpha_ids = [
                    row.get("alpha_id")
                    for row in rows
                    if isinstance(row, dict)
                    and isinstance(row.get("alpha_id"), str)
                    and row["alpha_id"]
                ]
                if len(alpha_ids) != len(group) or len(set(alpha_ids)) != len(
                    alpha_ids
                ):
                    raise ResearchError(
                        "diagnostic children unresolved; do not mark READ_BACK"
                    )
                probe_results.extend(
                    {"probe": probe, "simulation": row}
                    for probe, row in zip(group, rows)
                )
                self.simulation_cache.record_probe_batch(
                    {"dataset_id": dataset_id, "scope": scope},
                    expressions,
                    rows,
                    probe_settings,
                )
                atomic_write_json(
                    batch_dir / f"{label}_intent.json",
                    {
                        "status": "READ_BACK",
                        "expressions": expressions,
                        "settings": probe_settings,
                        "runner": runner_ref,
                    },
                )
                _emit_execution_event(
                    execution_context,
                    "regular.probe_simulation_readback_committed",
                    research_id=identity.research_id,
                    dataset_id=dataset_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                    simulation_intent_ref=str(batch_dir / f"{label}_intent.json"),
                    response_ref=str(batch_dir / f"{label}_raw.json"),
                    response_sha256=probe_response_sha256,
                )
        sources = {
            field_id: {dimension: set() for dimension in FIELD_EVIDENCE_KEYS}
            for field_id in core_fields
        }
        probe_observations = []
        probe_reports = []
        for field_id in core_fields:
            for dimension, key in FIELD_EVIDENCE_KEYS.items():
                if field_rows[field_id].get(key) is not None:
                    sources[field_id][dimension].add("catalog")
        for index, item in enumerate(probe_results):
            simulation = item["simulation"]
            if not isinstance(simulation, dict) or not simulation.get("alpha_id"):
                continue
            probe = item["probe"]
            probe_source = (batch_dir / f"probe_{index // 8 + 1}_raw.json").resolve()
            report = {
                "probe_id": f"probe:{index}",
                "field_id": probe.get("field_id"),
                "field_type": catalog.get(probe.get("field_id"), {}).get("type"),
                "measures": probe.get("measures", []),
                "expression": probe.get("expression"),
                "question": probe.get("question"),
                "economic_relevance": probe.get("economic_relevance"),
                "expected": probe.get("expected"),
                "failure_criterion": probe.get("failure_criterion"),
                "alpha_id": simulation.get("alpha_id"),
                "source": f"{probe_source}#alpha_id={simulation.get('alpha_id')}",
                "simulation": {
                    "alpha_id": simulation.get("alpha_id"),
                    "details": simulation.get("details"),
                },
            }
            probe_reports.append(report)
            details = simulation.get("details")
            is_data = details.get("is") if isinstance(details, dict) else None
            counts = None
            if isinstance(is_data, dict):
                long_count, short_count = (
                    is_data.get("longCount"),
                    is_data.get("shortCount"),
                )
                if all(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and value >= 0
                    for value in (long_count, short_count)
                ):
                    counts = {"long_count": long_count, "short_count": short_count}
            for dimension in probe["measures"]:
                if counts is None:
                    continue
                if dimension == "nominal_coverage" or (
                    dimension == "usable_observations"
                    and re.search(r"(?:!=|==)\s*0\b", probe["expression"])
                ):
                    sources[probe["field_id"]][dimension].add(f"probe:{index}")
                    observation = {
                        "source": report["source"],
                        "probe_id": report["probe_id"],
                        "field_id": probe["field_id"],
                        "dimension": dimension,
                        "observation": counts,
                        "limit": "stock counts are approximate and depend on handling",
                    }
                    probe_observations.append(observation)
                    report.setdefault("observations", []).append(observation)
        atomic_write_json(
            batch_dir / "probe_evidence.json",
            {
                "schema_version": 1,
                "dataset_id": dataset_id,
                "scope": {
                    key: scope.get(key) for key in ("region", "delay", "universe")
                },
                "observations": probe_reports,
            },
        )
        missing = [
            (field_id, dimension)
            for field_id in core_fields
            for dimension in required_dimensions[field_id]
            if not sources[field_id][dimension]
        ]
        if missing:
            preview = ", ".join(
                f"{field_id}/{dimension}" for field_id, dimension in missing[:8]
            )
            write_progress(
                f"缺少 {len(missing)} 项字段诊断证据，暂停构造表达式 · {preview}"
            )
            raise ResearchError(
                f"field diagnostics unresolved; batch construction blocked: {missing}"
            )

        _emit_execution_event(
            execution_context,
            "regular.field_diagnostics_completed",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            batch_ref=str(batch_dir),
            core_field_count=len(core_fields),
            probe_observation_count=len(probe_observations),
            probe_evidence_ref=str(batch_dir / "probe_evidence.json"),
        )
        return sources, probe_observations
