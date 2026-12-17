"""Regular preregistration, shared simulation execution and domain completion."""

from pathlib import Path
from alpha_research.simulation.coordinator import SimulationStopped
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.simulation.receipts import SimulationReadbackError
from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.scope import regular_delay
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.domain.events import emit_execution_event
from alpha_research.workflows.regular.contracts import (
    has_complete_runner_research,
    normalize_runner_result,
)
from alpha_research.progress import write_progress


class RegularSimulationService:
    def __init__(self, *, coordinator, cache, completion):
        self.coordinator = coordinator
        self.cache = cache
        self.completion = completion

    def remaining_budget(self):
        """Expose the shared coordinator budget without leaking its internals."""
        return self.coordinator.remaining_budget()

    @staticmethod
    def intent_path(batch_dir, label="production"):
        return Path(batch_dir) / (
            "simulation_intent.json"
            if label == "production"
            else f"{label}_intent.json"
        )

    def intent(self, batch_dir, label="production"):
        return self.coordinator.intents.load(
            self.intent_path(batch_dir, label)
        ).snapshot

    def prepare_probe(
        self, batch_dir, *, label, variants, settings, dataset_id, runner
    ):
        return self.coordinator.prepare(
            self.intent_path(batch_dir, label),
            workflow="diagnostic",
            run_id=runner["run_id"],
            batch_id=Path(batch_dir).name,
            request={"variants": variants, "dataset_id": dataset_id, "label": label},
            settings=settings,
            metadata={"runner": runner},
        )

    def submit(
        self, variants, settings, dataset_id, batch_dir, label, *, deferred=False
    ):
        regular_delay(settings["delay"])
        path = self.intent_path(batch_dir, label)
        intent = self.coordinator.intents.load(path).snapshot
        request = {"variants": variants, "dataset_id": dataset_id, "label": label}
        if request != intent["request"] or settings != intent["settings"]:
            raise ResearchError("simulation request differs from its locked intent")
        if any(not has_complete_runner_research(v.get("research")) for v in variants):
            raise ResearchError(
                "canonical simulation requires complete per-variant research evidence"
            )
        stage = "Alpha 回测" if label == "production" else "字段诊断回测"
        write_progress(
            f"正在派发{stage}，共 {len(variants)} 个表达式"
            if deferred else f"正在提交并等待{stage}结果，共 {len(variants)} 个表达式"
        )
        prefix = "simulation" if label == "production" else label
        try:
            response = self.coordinator.submit(
                path,
                response_path=Path(batch_dir)
                / f"{prefix}_{'handle' if deferred else 'response'}.json",
                deferred=deferred,
            )
            if deferred:
                return response.result
            self.coordinator.accept_readback(
                path,
                response,
                receipt_path=Path(batch_dir) / f"{prefix}_readback.json",
                expected_count=len(variants),
            )
        except (SimulationStopped, SimulationReadbackError) as exc:
            raise ResearchError(str(exc)) from exc
        raw = normalize_runner_result(response.result)
        atomic_write_json(Path(batch_dir) / f"{prefix}_raw.json", raw)
        if label == "production":
            BatchRepository(batch_dir).record_readback()
        return raw

    def collect(self, batch_dir, result, *, label="production"):
        prefix = "simulation" if label == "production" else label
        path = self.intent_path(batch_dir, label)
        record = self.coordinator.intents.load(path).snapshot
        response = self.coordinator.record_response(
            path, result, response_path=Path(batch_dir) / f"{prefix}_response.json"
        )
        self.coordinator.accept_readback(
            path,
            response,
            receipt_path=Path(batch_dir) / f"{prefix}_readback.json",
            expected_count=len(record["request"]["variants"]),
        )
        raw = normalize_runner_result(response.result)
        atomic_write_json(Path(batch_dir) / f"{prefix}_raw.json", raw)
        if label == "production":
            BatchRepository(batch_dir).record_readback()
        return raw

    def mark_unresolved(self, batch_dir, label):
        self.coordinator.mark_outcome_unknown(self.intent_path(batch_dir, label))

    def reconcile(self, batch_dir, label="production", *, deferred=False, allow_submit=False):
        path = self.intent_path(batch_dir, label)
        record = self.coordinator.intents.load(path).snapshot
        prefix = "simulation" if label == "production" else label
        response, _ = self.coordinator.reconcile(
            path,
            response_path=Path(batch_dir) / f"{prefix}_response.json",
            receipt_path=Path(batch_dir) / f"{prefix}_readback.json",
            expected_count=len(record["request"]["variants"]),
            deferred=deferred,
            handle_path=Path(batch_dir) / f"{prefix}_handle.json",
            allow_submit=allow_submit,
        )
        if deferred and response.result.get("status") in {"SUBMITTED", "UNSUBMITTED"}:
            return response.result
        raw = normalize_runner_result(response.result)
        atomic_write_json(Path(batch_dir) / f"{prefix}_raw.json", raw)
        if label == "production":
            BatchRepository(batch_dir).record_readback()
        return raw

    def prepare(
        self,
        batch_dir,
        prereg,
        runner_variants,
        platform_case_key,
        platform_run_id,
        *,
        execution_context=None,
    ):
        batch_dir = Path(batch_dir)
        prereg_path = batch_dir / "prereg.json"
        digest = BatchRepository(batch_dir).lock_preregistration(prereg)
        self.coordinator.prepare(
            self.intent_path(batch_dir),
            workflow="regular",
            run_id=platform_run_id,
            batch_id=batch_dir.name,
            request={
                "variants": runner_variants,
                "dataset_id": prereg["dataset_id"],
                "label": "production",
            },
            settings=prereg["simulation_settings"],
            metadata={
                "prereg_sha256": digest,
                "runner": {
                    "case_key": platform_case_key,
                    "run_id": platform_run_id,
                    "batch_id": batch_dir.name,
                    "label": "production",
                },
            },
        )
        emit_execution_event(
            execution_context,
            "regular.preregistration_locked",
            batch_ref=str(batch_dir),
            dataset_id=prereg["dataset_id"],
            expression_count=len(runner_variants),
            prereg_ref=str(prereg_path),
            prereg_sha256=digest,
            state_ref=str(batch_dir / "state.json"),
        )
        emit_execution_event(
            execution_context,
            "regular.simulation_intent_prepared",
            batch_ref=str(batch_dir),
            simulation_intent_ref=str(self.intent_path(batch_dir)),
            prereg_sha256=digest,
            expression_count=len(runner_variants),
        )
        if execution_context is not None:
            execution_context.bind_recovery_target("regular_batch", batch_dir)
        return digest

    def execute(
        self,
        batch_dir,
        prereg,
        runner_variants,
        platform_case_key,
        platform_run_id,
        *,
        execution_context=None,
        deferred=False,
    ):
        if deferred and execution_context is not None and execution_context.controlled:
            raise ResearchError(
                "deferred execution requires a multi-target recovery contract"
            )
        batch_dir = Path(batch_dir)
        digest = self.prepare(
            batch_dir,
            prereg,
            runner_variants,
            platform_case_key,
            platform_run_id,
            execution_context=execution_context,
        )
        emit_execution_event(
            execution_context,
            "regular.simulation_posting",
            batch_ref=str(batch_dir),
            simulation_intent_ref=str(self.intent_path(batch_dir)),
            expression_count=len(runner_variants),
        )
        try:
            raw = self.submit(
                runner_variants,
                prereg["simulation_settings"],
                prereg["dataset_id"],
                batch_dir,
                "production",
                deferred=deferred,
            )
        except SimulationBudgetExceeded:
            emit_execution_event(execution_context, "regular.simulation_budget_exhausted",
                                 batch_ref=str(batch_dir), submitted=False)
            raise
        except Exception as exc:
            emit_execution_event(
                execution_context,
                "regular.simulation_outcome_unknown",
                batch_ref=str(batch_dir),
                simulation_intent_ref=str(self.intent_path(batch_dir)),
                exception_type=type(exc).__name__,
            )
            raise
        if deferred:
            return raw
        expressions = [item["expression"] for item in prereg["variants"]]
        alpha_ids = [row["alpha_id"] for row in raw["alpha_results"]]
        self.cache.record_completed(
            expressions,
            prereg["dataset_id"],
            prereg["scope"],
            prereg["simulation_settings"],
        )
        emit_execution_event(
            execution_context,
            "regular.simulation_children_resolved",
            batch_ref=str(batch_dir),
            alpha_ids=alpha_ids,
            expression_count=len(expressions),
            response_ref=str(batch_dir / "simulation_response.json"),
            response_sha256=self.intent(batch_dir)["response_sha256"],
        )
        return self.completion.complete(
            batch_dir,
            prereg,
            alpha_ids,
            digest,
            prereg["simulation_settings"],
            execution_context=execution_context,
        )
