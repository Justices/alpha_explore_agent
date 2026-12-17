"""Reconcile existing Regular production and diagnostic evidence."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import (
    platform_settings,
    production_runner_variant,
    verified_runner,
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
from alpha_research.domain.events import emit_execution_event


from alpha_research.workflows.regular.batch_context import RecoveredDiagnostics


class BatchRecoveryService:
    def __init__(
        self,
        *,
        runs_root,
        config,
        decisions,
        stop_flag,
        simulation_cache,
        simulation,
        case_evidence,
        cases,
        completion,
        attribution,
    ):
        self.runs_root = Path(runs_root).resolve()
        self.config = config
        self.decisions = decisions
        self.stop_flag = stop_flag
        self.simulation_cache = simulation_cache
        self.simulation = simulation
        self.case_evidence = case_evidence
        self.cases = cases
        self.completion = completion
        self.attribution = attribution

    def validate_readback(self, batch_dir):
        """Validate all locked production evidence before scheduling any group."""
        batch_dir = Path(batch_dir).resolve()
        if not batch_dir.is_relative_to(self.runs_root):
            raise ResearchError("batch path outside research runs")
        context = BatchRepository(batch_dir).load_context()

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
        self._validate_intent(batch_dir, context, "production", variants, prereg["simulation_settings"])
        return batch_dir, context, intent, prereg, digest, variants

    def restore_readback(self, batch_dir, *, execution_context=None, deferred=False, allow_submit=True):
        batch_dir, context, _, prereg, _, variants = self.validate_readback(batch_dir)
        return self._restore(
            batch_dir, context, "production", variants, prereg["simulation_settings"],
            execution_context=execution_context, deferred=deferred, allow_submit=allow_submit,
        )

    def prefetch_qualification(self, batch_dir):
        """Only read optional diagnostics for an already verified READ_BACK receipt."""
        from alpha_research.workflows.regular.qualification_io import YearlyEvidence
        batch_dir = Path(batch_dir)
        if (batch_dir / "results.json").exists():
            return None
        batch_dir, _, intent, _, _, _ = self.validate_readback(batch_dir)
        if intent["status"] != "READ_BACK":
            return None
        receipt = BatchRepository(batch_dir).production_receipt()
        alpha_ids = [row["alpha_id"] for row in receipt.rows]
        # Capture binding before doing any external I/O.
        binding = YearlyEvidence.binding(batch_dir, receipt)
        rows = self.completion.batch_qualification.collect_yearly_evidence(batch_dir, alpha_ids)
        return YearlyEvidence.capture(binding, rows)

    def recover(self, batch_dir: Path, *, execution_context=None, prefetched_yearly=None) -> dict:
        identity = BatchRepository(batch_dir).decision_identity()
        batch_dir, context, intent, prereg, digest, variants = self.validate_readback(batch_dir)
        prereg_path = batch_dir / "prereg.json"
        production_intent = batch_dir / "simulation_intent.json"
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
            emit_execution_event(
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
            BatchRepository(batch_dir).record_results()
            self.attribution.finalize_remedy_outcome(batch_dir, prereg)
            self.cases.record_completed(
                case_path.stem,
                prereg=prereg,
                research_id=context.research_id,
                batch_ref=batch_dir,
                ledger_ref=case_path,
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
            )
            if result.get("attribution_status") in {"pending", "unresolved"}:
                if not context.research_id.startswith("regular:campaign:"):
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
            **({"prefetched_yearly": prefetched_yearly} if prefetched_yearly is not None else {}),
        )

    def _validate_intent(self, batch_dir, context, label, variants, settings):
        intent = self.simulation.intent(batch_dir, label)
        runner = verified_runner(intent, batch_dir, context, label, variants, settings)
        return intent, runner

    def _restore(
        self, batch_dir, context, label, variants, settings, *, execution_context=None,
        deferred=False, allow_submit=True,
    ):
        intent, runner = self._validate_intent(batch_dir, context, label, variants, settings)
        if intent["status"] in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            if not allow_submit:
                return {"status": "UNSUBMITTED"}
            if self.stop_flag and self.stop_flag.exists():
                raise ResearchError("stop flag is set; no new simulation posted")
            emit_execution_event(
                execution_context,
                "regular.recovery_simulation_posting",
                batch_ref=str(batch_dir),
                probe_batch=label,
            )
            return self.simulation.submit(
                variants, settings, context.dataset_id, batch_dir, label, deferred=deferred
            )
        emit_execution_event(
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
            raw = self.simulation.reconcile(batch_dir, label, deferred=deferred, allow_submit=allow_submit)
        except Exception as exc:
            atomic_write_json(
                batch_dir / f"{label}_runner_recovery.json",
                {
                    **report,
                    "status": "UNRESOLVED",
                    "reason": f"{type(exc).__name__}: {str(exc)[:1000]}",
                },
            )
            emit_execution_event(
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
            {**report, "status": raw.get("status", "RESUMED"), "result_rows": len(raw.get("alpha_results", []))},
        )
        emit_execution_event(
            execution_context,
            "regular.canonical_runner_resume_completed",
            batch_ref=str(batch_dir),
            probe_batch=label,
        )
        return raw

    def restore_probe(self, context, group, *, execution_context, deferred, allow_submit):
        return self._restore(
            context.batch_dir, context, group.name, group.variants(context.dataset_id),
            platform_settings(context.scope, probe=True), execution_context=execution_context,
            deferred=deferred, allow_submit=allow_submit,
        )

    def recover_diagnostics(
        self, batch_dir, *, completed_only=False, execution_context=None
    ):
        identity = BatchRepository(batch_dir).decision_identity()
        emit_execution_event(
            execution_context,
            "regular.probe_recovery_started",
            batch_ref=str(batch_dir),
            completed_only=completed_only,
        )
        context_path = batch_dir / "batch_context.json"
        plan_path = batch_dir / "probe_plan.json"
        if not context_path.exists():
            raise ResearchError("probe recovery context is incomplete")
        context = BatchRepository(batch_dir).load_context()
        from alpha_research.workflows.regular.field_diagnostics import measured_contract
        if measured_contract(context):
            from alpha_research.workflows.regular.mechanism_sharing import capture_memory_namespace
            if capture_memory_namespace(batch_dir, self.simulation.coordinator.gateway) != context.memory_account_namespace:
                raise ResearchError("diagnostic recovery account identity changed")
        if not plan_path.exists():
            if completed_only:
                raise ResearchError("completed diagnostic probe plan is unavailable")
            if list(batch_dir.glob("probe_*_intent.json")):
                raise ResearchError(
                    "diagnostic intents are missing their original plan"
                )
            if measured_contract(context):
                return RecoveredDiagnostics(context=context, results_json="[]", probe_plan_json="{}")
            plan = (
                _decision := self.decisions.decide(
                    "plan_probes",
                    {
                        "objective": context.objective,
                        "scope": context.scope,
                        "dataset_id": context.dataset_id,
                        "fields": _field_summaries(context.fields),
                    },
                    identity=identity,
                )
            ).decision
        else:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if measured_contract(context):
            from alpha_research.workflows.regular.field_probe_plan import validate_plan
            locked = BatchRepository(batch_dir).get().probe_plan_sha256
            validate_plan(context, plan)
            if locked is None and not list(batch_dir.glob("probe_*_intent.json")):
                # Recover the plan-write/aggregate-write crash gap before any POST.
                BatchRepository(batch_dir).record_diagnostics(plan)
            elif locked is None or hashlib.sha256(plan_path.read_bytes()).hexdigest() != locked:
                raise ResearchError("diagnostic recovery requires the original locked probe plan")
        probes = plan.get("probes")
        if not isinstance(probes, list):
            raise ResearchError("probe plan is unreadable")
        if context.field_prestudy is not None and not completed_only:
            # The queue validates the full prefix and restores all original
            # readers before dispatching the unsubmitted tail.
            return RecoveredDiagnostics(context=context, results_json="[]",
                                        probe_plan_json=json.dumps(plan, allow_nan=False))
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
            expected_settings = platform_settings(context.scope, probe=True)
            variants = [
                {
                    "name": f"probe_{offset + index + 1}",
                    "expression": probe["expression"],
                    "dataset": context.dataset_id,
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
                context.dataset_id, context.scope, expressions, rows, expected_settings
            )
            emit_execution_event(
                execution_context,
                "regular.probe_recovery_readback_committed",
                research_id=identity.research_id,
                batch_ref=str(batch_dir),
                probe_batch=label,
                alpha_ids=alpha_ids,
                response_ref=str(raw_path),
                simulation_intent_ref=str(intent_path),
            )
        emit_execution_event(
            execution_context,
            "regular.probe_recovery_completed",
            research_id=identity.research_id,
            batch_ref=str(batch_dir),
            recovered_probe_count=len(results),
        )
        return RecoveredDiagnostics(
            context=context,
            results_json=json.dumps(results, allow_nan=False),
            probe_plan_json=json.dumps(plan, allow_nan=False),
        )
