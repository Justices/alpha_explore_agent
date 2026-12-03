"""Reconcile existing Regular production and diagnostic evidence."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import (
    platform_settings,
    production_runner_variant,
)
from datetime import datetime
from pathlib import Path
import hashlib
from alpha_research.state.store import (
    atomic_write_json,
    read_json,
    verify_prereg,
)
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _field_summaries,
)
from alpha_research.workflows.regular.events import _emit_execution_event


from dataclasses import dataclass


@dataclass(frozen=True)
class RecoveredDiagnostics:
    context: dict
    results: tuple


class BatchRecoveryService:
    def __init__(
        self,
        *,
        runs_root,
        gateway,
        config,
        decisions,
        stop_flag,
        simulation_cache,
        simulation,
        case_evidence,
        campaigns,
        completion,
        attribution,
    ):
        self.runs_root = Path(runs_root).resolve()
        self.gateway = gateway
        self.config = config
        self.decisions = decisions
        self.stop_flag = stop_flag
        self.simulation_cache = simulation_cache
        self.simulation = simulation
        self.case_evidence = case_evidence
        self.campaigns = campaigns
        self.completion = completion
        self.attribution = attribution

    def recover(self, batch_dir: Path, *, execution_context=None) -> dict:
        identity = BatchRepository.decision_identity(batch_dir)
        batch_dir = Path(batch_dir).resolve()
        if not batch_dir.is_relative_to(self.runs_root):
            raise ResearchError("batch path outside research runs")
        context = read_json(batch_dir / "batch_context.json")
        if not isinstance(context, dict):
            raise ResearchError("batch context is unreadable")

        production_intent = batch_dir / "simulation_intent.json"
        if not production_intent.is_file():
            raise ResearchError("production recovery requires an existing intent")
        intent = self.simulation.intent(batch_dir)
        prereg_path = batch_dir / "prereg.json"
        state = read_json(batch_dir / "state.json")
        if not verify_prereg(prereg_path, state):
            raise ResearchError("pre-registration hash mismatch; recovery blocked")
        prereg = read_json(prereg_path)
        digest = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
        if intent["metadata"].get("prereg_sha256") != digest:
            raise ResearchError(
                "intent pre-registration hash mismatch; recovery blocked"
            )
        variants = [
            production_runner_variant(
                prereg["proposal"], variant, prereg["dataset_id"], index + 1
            )
            for index, variant in enumerate(prereg["variants"])
        ]
        raw = self._restore(
            batch_dir,
            context,
            "production",
            variants,
            prereg["simulation_settings"],
            execution_context=execution_context,
        )
        alpha_ids = [row["alpha_id"] for row in raw["alpha_results"]]
        if (batch_dir / "results.json").exists():
            result_path = batch_dir / "results.json"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
            if (
                result.get("alpha_ids") != alpha_ids
                or result.get("dataset_id") != prereg["dataset_id"]
            ):
                raise ResearchError(
                    "saved results differ from the verified simulation receipt"
                )
            _emit_execution_event(
                execution_context,
                "regular.recovery_readback_reused",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                simulation_intent_ref=str(production_intent),
                results_ref=str(result_path),
                alpha_ids=result.get("alpha_ids", []),
            )
            simulation_settings = intent["settings"]
            self.simulation_cache.record_completed(
                [item["expression"] for item in prereg["variants"]],
                prereg["dataset_id"],
                prereg["scope"],
                simulation_settings,
            )
            case_path = self.case_evidence.case_path(
                prereg["objective"], prereg["scope"]
            )
            result.setdefault("batch_dir", str(batch_dir))
            self.attribution.finalize_remedy_outcome(batch_dir, prereg)
            self.campaigns.update(
                case_path.stem,
                objective=prereg["objective"],
                scope={
                    key: prereg["scope"][key] for key in ("region", "universe", "delay")
                },
                current_dataset=prereg["dataset_id"],
                dataset_state="evaluated",
                current_batch=None,
                candidate_ledger_ref=str(case_path),
                selection_mode=(prereg.get("dataset_selection") or {}).get("mode"),
                locked=(prereg.get("dataset_selection") or {}).get("mode") == "fixed",
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
                status="batch_complete",
            )
            if result.get("attribution_status") in {"pending", "unresolved"}:
                if not str(context.get("research_id", "")).startswith(
                    "regular:campaign:"
                ):
                    return self.attribution.attribute_saved_batch(batch_dir, result)
            return result
        self.simulation_cache.record_completed(
            [v["expression"] for v in variants],
            prereg["dataset_id"],
            prereg["scope"],
            prereg["simulation_settings"],
        )
        return self.completion.complete(
            batch_dir,
            prereg,
            alpha_ids,
            digest,
            prereg["simulation_settings"],
            execution_context=execution_context,
        )

    def _restore(
        self, batch_dir, context, label, variants, settings, *, execution_context=None
    ):
        intent = self.simulation.intent(batch_dir, label)
        runner = {
            "case_key": context["platform_case_key"],
            "run_id": context["platform_run_id"],
            "batch_id": batch_dir.name,
            "label": label,
        }
        request = {
            "variants": variants,
            "dataset_id": context["dataset_id"],
            "label": label,
        }
        if (
            intent["request"] != request
            or intent["settings"] != settings
            or intent["metadata"].get("runner") != runner
            or intent["run_id"] != runner["run_id"]
            or intent["batch_id"] != batch_dir.name
            or intent["workflow"]
            != ("regular" if label == "production" else "diagnostic")
        ):
            raise ResearchError(
                "simulation intent differs from locked research evidence"
            )
        if intent["status"] in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            if self.stop_flag and self.stop_flag.exists():
                raise ResearchError("stop flag is set; no new simulation posted")
            self.gateway.call(
                "set_case", case_key=runner["case_key"], run_id=runner["run_id"]
            )
            _emit_execution_event(
                execution_context,
                "regular.recovery_simulation_posting",
                batch_ref=str(batch_dir),
                probe_batch=label,
            )
            return self.simulation.submit(
                variants, settings, context["dataset_id"], batch_dir, label
            )
        _emit_execution_event(
            execution_context,
            "regular.canonical_runner_resume_started",
            batch_ref=str(batch_dir),
            probe_batch=label,
            runner_run_id=runner["run_id"],
        )
        report = {
            "runner": runner,
            "recovered_at": datetime.now().astimezone().isoformat(),
        }
        try:
            raw = self.simulation.reconcile(batch_dir, label)
        except Exception as exc:
            atomic_write_json(
                batch_dir / f"{label}_runner_recovery.json",
                {
                    **report,
                    "status": "UNRESOLVED",
                    "reason": f"{type(exc).__name__}: {str(exc)[:1000]}",
                },
            )
            _emit_execution_event(
                execution_context,
                "regular.canonical_runner_resume_blocked",
                batch_ref=str(batch_dir),
                probe_batch=label,
                exception_type=type(exc).__name__,
            )
            raise ResearchError(
                "original simulation remains unresolved; no simulation reposted"
            ) from exc
        atomic_write_json(
            batch_dir / f"{label}_runner_recovery.json",
            {**report, "status": "RESUMED", "result_rows": len(raw["alpha_results"])},
        )
        _emit_execution_event(
            execution_context,
            "regular.canonical_runner_resume_completed",
            batch_ref=str(batch_dir),
            probe_batch=label,
        )
        return raw

    def recover_diagnostics(
        self, batch_dir, *, completed_only=False, execution_context=None
    ):
        identity = BatchRepository.decision_identity(batch_dir)
        _emit_execution_event(
            execution_context,
            "regular.probe_recovery_started",
            batch_ref=str(batch_dir),
            completed_only=completed_only,
        )
        context_path = batch_dir / "batch_context.json"
        plan_path = batch_dir / "probe_plan.json"
        if not context_path.exists():
            raise ResearchError("probe recovery context is incomplete")
        context = json.loads(context_path.read_text(encoding="utf-8"))
        if not isinstance(context, dict) or any(
            not isinstance(context.get(key), str) or not context[key].strip()
            for key in ("platform_case_key", "platform_run_id")
        ):
            raise ResearchError(
                "probe recovery runner reference is missing; reconcile or void the draft before restarting"
            )
        self.gateway.call(
            "set_case",
            case_key=context["platform_case_key"],
            run_id=context["platform_run_id"],
        )
        if not plan_path.exists():
            if completed_only:
                raise ResearchError("completed diagnostic probe plan is unavailable")
            plan = (
                _decision := self.decisions.decide(
                    "plan_probes",
                    {
                        "objective": context["objective"],
                        "scope": context["scope"],
                        "dataset_id": context["dataset_id"],
                        "fields": _field_summaries(context["fields"]),
                    },
                    identity=identity,
                )
            ).decision
            atomic_write_json(plan_path, plan)
        else:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        probes = plan.get("probes")
        if not isinstance(probes, list):
            raise ResearchError("probe plan is unreadable")
        results = []
        for offset in range(0, len(probes), 8):
            group = probes[offset : offset + 8]
            label = f"probe_{offset // 8 + 1}"
            intent_path = batch_dir / f"{label}_intent.json"
            if not intent_path.exists():
                if completed_only:
                    raise ResearchError(
                        "completed diagnostic probe intent is unavailable"
                    )
                break  # no POST for this group: resume from this point
            intent = self.simulation.intent(batch_dir, label)
            if completed_only and intent["status"] != "READ_BACK":
                raise ResearchError(
                    "diagnostic probe requires recovery before continuation"
                )
            expressions = [probe["expression"] for probe in group]
            expected_settings = platform_settings(context["scope"], probe=True)
            variants = [
                {
                    "name": f"probe_{offset + index + 1}",
                    "expression": probe["expression"],
                    "dataset": context["dataset_id"],
                    "research": probe["research"],
                }
                for index, probe in enumerate(group)
            ]
            raw = self._restore(
                batch_dir,
                context,
                label,
                variants,
                expected_settings,
                execution_context=execution_context,
            )
            rows = raw["alpha_results"]
            alpha_ids = [row["alpha_id"] for row in rows]
            raw_path = batch_dir / f"{label}_raw.json"
            results.extend(
                {"probe": probe, "simulation": row} for probe, row in zip(group, rows)
            )
            self.simulation_cache.record_probe_batch(
                context, expressions, rows, expected_settings
            )
            _emit_execution_event(
                execution_context,
                "regular.probe_recovery_readback_committed",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                probe_batch=label,
                alpha_ids=alpha_ids,
                response_ref=str(raw_path),
                simulation_intent_ref=str(intent_path),
            )
        _emit_execution_event(
            execution_context,
            "regular.probe_recovery_completed",
            research_id=identity.research_id,
            batch_ref=str(batch_dir),
            recovered_probe_count=len(results),
        )
        return RecoveredDiagnostics(context=context, results=tuple(results))
