"""Reconcile existing Regular production and diagnostic evidence."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import (
    normalize_runner_result,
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
from alpha_research.simulation.matching import match_alphas_detailed
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _rows,
    _field_summaries,
)
from alpha_research.workflows.regular.events import _emit_execution_event


from dataclasses import dataclass
from alpha_research.workflows.regular.contracts import saved_research_id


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
        intent = json.loads(production_intent.read_text(encoding="utf-8"))
        prereg_path = batch_dir / "prereg.json"
        state = json.loads((batch_dir / "state.json").read_text(encoding="utf-8"))
        if not verify_prereg(prereg_path, state):
            raise ResearchError("pre-registration hash mismatch; recovery blocked")
        if intent.get("status") == "READ_BACK":
            result_path = batch_dir / "results.json"
            if not result_path.exists():
                raise ResearchError(
                    "READ_BACK intent has no saved results; recovery blocked"
                )
            result = json.loads(result_path.read_text(encoding="utf-8"))
            prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
            _emit_execution_event(
                execution_context,
                "regular.recovery_readback_reused",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                simulation_intent_ref=str(production_intent),
                results_ref=str(result_path),
                alpha_ids=result.get("alpha_ids", []),
            )
            simulation_settings = (
                intent.get("settings")
                or prereg.get("simulation_settings")
                or platform_settings(prereg["scope"])
            )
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
        expressions = intent["expressions"]
        raw_path = batch_dir / "simulation_raw.json"
        raw = (
            json.loads(raw_path.read_text(encoding="utf-8"))
            if raw_path.exists()
            else None
        )
        if intent.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
            variants = prereg.get("variants")
            runner = intent.get("runner")
            if (
                intent.get("prereg_sha256")
                != hashlib.sha256(prereg_path.read_bytes()).hexdigest()
                or not isinstance(variants, list)
                or [
                    item.get("expression")
                    for item in variants
                    if isinstance(item, dict)
                ]
                != expressions
                or intent.get("settings") != prereg.get("simulation_settings")
                or not isinstance(runner, dict)
                or runner.get("batch_id") != batch_dir.name
                or runner.get("label") != "production"
                or not all(
                    isinstance(runner.get(key), str) and runner[key]
                    for key in ("case_key", "run_id")
                )
            ):
                raise ResearchError(
                    "unsubmitted simulation evidence changed; recovery blocked"
                )
            if self.stop_flag and self.stop_flag.exists():
                raise ResearchError("stop flag is set; no new simulation posted")
            _emit_execution_event(
                execution_context,
                "regular.recovery_simulation_posting",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                simulation_intent_ref=str(production_intent),
            )
            self.gateway.call(
                "set_case", case_key=runner["case_key"], run_id=runner["run_id"]
            )
            runner_variants = [
                production_runner_variant(
                    prereg["proposal"], variant, prereg["dataset_id"], index + 1
                )
                for index, variant in enumerate(variants)
            ]
            try:
                raw = self.simulation.submit(
                    runner_variants,
                    intent["settings"],
                    prereg["dataset_id"],
                    batch_dir,
                    "production",
                )
            except Exception as exc:
                _emit_execution_event(
                    execution_context,
                    "regular.recovery_simulation_outcome_unknown",
                    research_id=identity.research_id,
                    batch_ref=str(batch_dir),
                    simulation_intent_ref=str(production_intent),
                    exception_type=type(exc).__name__,
                )
                raise
            atomic_write_json(raw_path, raw)
            _emit_execution_event(
                execution_context,
                "regular.recovery_response_received",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                response_ref=str(raw_path),
                response_sha256=hashlib.sha256(
                    json.dumps(
                        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                ).hexdigest(),
            )
        rows = raw.get("alpha_results") if isinstance(raw, dict) else None
        if len(expressions) == 1 and isinstance(raw, dict) and raw.get("alpha_id"):
            rows = [raw]
        if not isinstance(rows, list) or len(rows) != len(expressions):
            raw = self.reconcile_receipt(
                intent,
                batch_dir,
                raw_path,
                "production",
                execution_context=execution_context,
            )
            rows = raw.get("alpha_results") if isinstance(raw, dict) else None
        if isinstance(rows, list) and len(rows) == len(expressions):
            alpha_ids = [
                row.get("alpha_id")
                for row in rows
                if isinstance(row, dict) and row.get("alpha_id")
            ]
            if len(alpha_ids) == len(expressions) and len(set(alpha_ids)) == len(
                alpha_ids
            ):
                prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                self.simulation_cache.record_completed(
                    expressions,
                    prereg["dataset_id"],
                    prereg["scope"],
                    intent["settings"],
                )
                _emit_execution_event(
                    execution_context,
                    "regular.recovery_alpha_readback_resolved",
                    research_id=identity.research_id,
                    batch_ref=str(batch_dir),
                    alpha_ids=alpha_ids,
                    response_ref=str(raw_path),
                )
                return self.completion.complete(
                    batch_dir,
                    prereg,
                    alpha_ids,
                    intent["prereg_sha256"],
                    intent.get("settings"),
                    execution_context=execution_context,
                )
        recent = self._recent_alphas()
        matched, missing, match_notes = match_alphas_detailed(
            expressions, intent["settings"], recent
        )
        atomic_write_json(
            batch_dir / "recovery.json",
            {
                "status": "UNRESOLVED_PROVENANCE",
                "possible_matches": {
                    expr: row.get("id") for expr, row in matched.items()
                },
                "missing": missing,
                "settings_missing_keys": match_notes,
            },
        )
        raise ResearchError(
            "account matches lack runner provenance; no simulation reposted"
        )

    def _recent_alphas(self):
        recent = []
        for offset in range(0, 20000, 200):
            page = _rows(
                self.gateway.call(
                    "get_user_alphas", stage="IS", limit=200, offset=offset
                )
            )
            recent.extend(page)
            if len(page) < 200:
                return recent
        raise ResearchError("account listing incomplete; recovery remains pending")

    def reconcile_receipt(
        self, intent, batch_dir, raw_path, label, *, execution_context=None
    ):
        runner = intent.get("runner") if isinstance(intent, dict) else None
        if not isinstance(runner, dict):
            return None
        _emit_execution_event(
            execution_context,
            "regular.canonical_runner_resume_started",
            batch_ref=str(batch_dir),
            probe_batch=label,
            runner_run_id=runner.get("run_id"),
            simulation_intent_ref=str(Path(batch_dir) / f"{label}_intent.json")
            if label != "production"
            else str(Path(batch_dir) / "simulation_intent.json"),
        )
        try:
            raw = normalize_runner_result(
                self.gateway.call("resume_simulation_batch", **runner)
            )
            atomic_write_json(raw_path, raw)
            _emit_execution_event(
                execution_context,
                "regular.canonical_runner_resume_completed",
                batch_ref=str(batch_dir),
                probe_batch=label,
                response_ref=str(raw_path),
                response_sha256=hashlib.sha256(
                    json.dumps(
                        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                ).hexdigest(),
            )
            atomic_write_json(
                Path(batch_dir) / f"{label}_runner_recovery.json",
                {
                    "status": "RESUMED",
                    "runner": runner,
                    "result_rows": len(raw["alpha_results"]),
                    "recovered_at": datetime.now().astimezone().isoformat(),
                },
            )
            return raw
        except Exception as exc:
            _emit_execution_event(
                execution_context,
                "regular.canonical_runner_resume_blocked",
                batch_ref=str(batch_dir),
                probe_batch=label,
                exception_type=type(exc).__name__,
            )
            atomic_write_json(
                Path(batch_dir) / f"{label}_runner_recovery.json",
                {
                    "status": "UNRESOLVED",
                    "runner": runner,
                    "reason": f"{type(exc).__name__}: {str(exc)[:1000]}",
                    "recovered_at": datetime.now().astimezone().isoformat(),
                },
            )
            return None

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
        recent = None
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
            intent = json.loads(intent_path.read_text(encoding="utf-8"))
            if completed_only and intent.get("status") != "READ_BACK":
                raise ResearchError(
                    "diagnostic probe requires recovery before continuation"
                )
            expressions = [probe["expression"] for probe in group]
            if intent.get("expressions") != expressions:
                raise ResearchError("diagnostic intent differs from saved plan")
            expected_settings = platform_settings(context["scope"], probe=True)
            if intent.get("settings") != expected_settings:
                raise ResearchError("diagnostic settings changed; recovery blocked")
            raw_path = batch_dir / f"{label}_raw.json"
            raw = (
                json.loads(raw_path.read_text(encoding="utf-8"))
                if raw_path.exists()
                else None
            )
            if raw is None and intent.get("status") in {
                "PREPARED",
                "STOPPED_BEFORE_SUBMISSION",
            }:
                runner = intent.get("runner")
                if (
                    not isinstance(runner, dict)
                    or runner.get("case_key") != context["platform_case_key"]
                    or runner.get("run_id") != context["platform_run_id"]
                    or runner.get("batch_id") != batch_dir.name
                    or runner.get("label") != label
                ):
                    raise ResearchError(
                        "unsubmitted diagnostic runner evidence changed"
                    )
                if self.stop_flag and self.stop_flag.exists():
                    raise ResearchError("stop flag is set; no new simulation posted")
                variants = [
                    {
                        "name": f"probe_{offset + index + 1}",
                        "expression": probe["expression"],
                        "dataset": context["dataset_id"],
                        "research": probe["research"],
                    }
                    for index, probe in enumerate(group)
                ]
                _emit_execution_event(
                    execution_context,
                    "regular.probe_recovery_simulation_posting",
                    research_id=identity.research_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                    simulation_intent_ref=str(intent_path),
                )
                try:
                    raw = self.simulation.submit(
                        variants,
                        expected_settings,
                        context["dataset_id"],
                        batch_dir,
                        label,
                    )
                except Exception as exc:
                    _emit_execution_event(
                        execution_context,
                        "regular.probe_recovery_outcome_unknown",
                        research_id=identity.research_id,
                        batch_ref=str(batch_dir),
                        probe_batch=label,
                        simulation_intent_ref=str(intent_path),
                        exception_type=type(exc).__name__,
                    )
                    raise
                atomic_write_json(raw_path, raw)
                _emit_execution_event(
                    execution_context,
                    "regular.probe_recovery_response_received",
                    research_id=identity.research_id,
                    batch_ref=str(batch_dir),
                    probe_batch=label,
                    response_ref=str(raw_path),
                    response_sha256=hashlib.sha256(
                        json.dumps(
                            raw,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest(),
                )
            rows = raw.get("alpha_results") if isinstance(raw, dict) else None
            if len(group) == 1 and isinstance(raw, dict) and raw.get("alpha_id"):
                rows = [raw]
            if not isinstance(rows, list) or len(rows) != len(group):
                if completed_only:
                    raise ResearchError(
                        "completed diagnostic probe result is unavailable"
                    )
                raw = self.reconcile_receipt(
                    intent,
                    batch_dir,
                    raw_path,
                    label,
                    execution_context=execution_context,
                )
                rows = raw.get("alpha_results") if isinstance(raw, dict) else None
            if not isinstance(rows, list) or len(rows) != len(group):
                if recent is None:
                    recent = self._recent_alphas()
                matched, missing, match_notes = match_alphas_detailed(
                    expressions, expected_settings, recent
                )
                atomic_write_json(
                    batch_dir / f"{label}_recovery.json",
                    {
                        "status": "UNRESOLVED_PROVENANCE",
                        "possible_matches": {
                            expr: row.get("id") for expr, row in matched.items()
                        },
                        "missing": missing,
                        "settings_missing_keys": match_notes,
                    },
                )
                raise ResearchError(
                    "diagnostic account matches lack runner provenance; no simulation reposted"
                )
            alpha_ids = [
                row.get("alpha_id")
                for row in rows
                if isinstance(row, dict)
                and isinstance(row.get("alpha_id"), str)
                and row["alpha_id"]
            ]
            if len(alpha_ids) != len(group) or len(set(alpha_ids)) != len(alpha_ids):
                raise ResearchError(
                    "diagnostic reconciliation returned invalid Alpha IDs"
                )
            results.extend(
                {"probe": probe, "simulation": row} for probe, row in zip(group, rows)
            )
            self.simulation_cache.record_probe_batch(
                context, expressions, rows, expected_settings
            )
            atomic_write_json(
                intent_path,
                {
                    "status": "READ_BACK",
                    "expressions": expressions,
                    "settings": expected_settings,
                    "runner": intent.get("runner"),
                },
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
