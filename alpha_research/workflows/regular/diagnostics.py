"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.probe_dispatcher import ProbeDispatcher
import re
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.domain.field_probe_policy import FIELD_EVIDENCE_KEYS
from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.domain.events import emit_execution_event


class DiagnosticService:
    def __init__(self, *, gateway, simulation, simulation_cache, slots, stop_flag, restore_probe,
                 submission_lock=None):
        self.submission_lock = submission_lock
        self.slots = slots
        self.stop_flag = stop_flag
        self.restore_probe = restore_probe
        self.gateway = gateway
        self.simulation = simulation
        self.simulation_cache = simulation_cache

    def collect(
        self,
        *,
        probes,
        probe_results,
        context,
        execution_context,
        core_fields,
        field_rows,
        catalog,
        required_dimensions,
    ):
        batch_dir, dataset_id, scope = context.batch_dir, context.dataset_id, context.scope
        identity = BatchRepository(batch_dir).decision_identity()
        if len(probe_results) < len(probes):
            dispatcher = ProbeDispatcher(
                context=context, execution_context=execution_context, gateway=self.gateway,
                submission_lock=self.submission_lock,
                simulation=self.simulation, cache=self.simulation_cache,
                slots=self.slots, stop_flag=self.stop_flag, restore_probe=self.restore_probe,
            )
            probe_results.extend(dispatcher.run(probes, start=len(probe_results)))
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
            probe_source = (batch_dir / f"probe_{index // GROUP_SIZE + 1}_raw.json").resolve()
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

        emit_execution_event(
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
