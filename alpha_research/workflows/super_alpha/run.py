"""Execute one native Super definition through owned run transitions."""

from alpha_research.domain.execution import ExecutionContext

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alpha_research.expressions.super_alpha import SuperScopeError
from alpha_research.simulation.receipts import SimulationReadbackError
from alpha_research.workflows.iteration import is_stop_requested
from alpha_research.domain.events import emit_execution_event
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class SuperRunRunner:
    def __init__(
        self,
        *,
        simulation,
        runs,
        proposals,
        completion,
        stop_flag,
        scope_resolver,
        state_root,
    ):
        self.simulation = simulation
        self.runs = runs
        self.proposals = proposals
        self.completion = completion
        self.stop_flag = stop_flag
        self.scope_resolver = scope_resolver
        self.state_root = Path(state_root).resolve()

    def execute(
        self,
        *,
        region,
        objective,
        delay=None,
        execution_context=None,
        preparation_handoff=None,
        research_id=None,
    ):
        if preparation_handoff is None:
            self.simulation.check_budget()
        run_id = uuid4().hex
        research_id = research_id or f"super:{run_id}"
        context = execution_context or ExecutionContext()
        context.bind_research_identity(research_id)
        logger.info("Super 研究开始 run_id=%s", run_id)
        emit_execution_event(
            context,
            "super.research_started",
            research_id=research_id,
            run_id=run_id,
            region=region,
            delay=delay,
        )
        prepared = self.scope_resolver.prepare(
            region=region, objective=objective, delay=delay, run_id=run_id
        )
        emit_execution_event(
            context,
            "super.platform_preflight_completed",
            research_id=research_id,
            **prepared,
        )
        run = self.runs.save_super(
            self.runs.load_super(run_id).bind_research(research_id)
        )
        if run.execution.status != "prepared":
            return {**prepared, **self.completion.result(run)}
        run_path = Path(run.platform_record_ref)
        proposed = self.proposals.construct(
            run=run.scope_evidence(),
            run_path=run_path,
            region=region,
            objective=objective,
            delay=delay,
            research_id=research_id,
            execution_context=context,
            preparation_only=preparation_handoff is not None,
            stopped=lambda: is_stop_requested(self.stop_flag),
        )
        proposal = proposed.proposal
        run = self.runs.save_super(
            run.lock_definition(
                proposal,
                proposal_sha256=proposed.proposal_sha256,
                definition_sha256=proposed.definition_sha256,
            )
        )
        if proposed.duplicate:
            run = self.runs.save_super(
                run.with_execution(run.execution.reject_duplicate())
            )
            return {
                **self.completion.result(run),
                "status": "DUPLICATE_PROPOSAL_BLOCKED",
            }
        batch_id = (
            datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
        )
        prereg_path = run_path.with_name(f"{run_id}_{batch_id}_prereg.json")
        self.runs.write_evidence(
            prereg_path,
            {
                "workflow": "super",
                "run_id": run_id,
                "batch_id": batch_id,
                "region": region,
                "objective": objective,
                "proposal": proposal,
                "validation": proposed.validation,
                "rule_pack_ref": str(proposed.pack_path),
                "platform_pool_observed_at": run.observed_at,
                "registered_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        run = self.runs.save_super(
            run.with_execution(run.execution.preregister(batch_id, prereg_path))
        )
        emit_execution_event(
            context,
            "super.proposal_validated",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            validation_status="PASS",
            prereg_ref=str(prereg_path),
        )
        request = {
            "selection": proposal["selection"],
            "combo": proposal["combo"],
            "research": {
                key: proposal[key]
                for key in ("hypothesis", "rationale", "failure_criterion")
            },
        }
        logger.info("Super 定义已锁定并预登记 run_id=%s batch_id=%s", run_id, batch_id)
        if preparation_handoff is not None:
            if not callable(preparation_handoff):
                raise SuperScopeError("preparation handoff must be callable")
            manifest = preparation_handoff(
                {
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "request": request,
                    "settings": proposal["settings"],
                }
            )
            run = self.runs.save_super(
                run.with_execution(
                    run.execution.await_authorization(manifest.get("manifest_ref"))
                )
            )
            return {
                **self.completion.result(run),
                "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
                "manifest": manifest,
            }
        if is_stop_requested(self.stop_flag):
            run = self.runs.save_super(run.with_execution(run.execution.stop()))
            return {**self.completion.result(run), "status": "USER_STOPPED"}
        intent_path = run_path.with_name(f"{run_id}_{batch_id}_simulation_intent.json")
        self.simulation.prepare(
            intent_path,
            workflow="super",
            run_id=run_id,
            batch_id=batch_id,
            request=request,
            settings=proposal["settings"],
        )
        run = self.runs.save_super(
            run.with_execution(run.execution.prepare_submission(intent_path))
        )
        emit_execution_event(
            context,
            "super.simulation_intent_prepared",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        context.bind_recovery_target("simulation_intent", intent_path)
        self.simulation.reserve_budget(intent_path)
        run = self.runs.save_super(run.with_execution(run.execution.begin_submission()))
        emit_execution_event(
            context,
            "super.simulation_posting",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        response_path = run_path.with_name(f"{run_id}_{batch_id}_response.json")
        try:
            response = self.simulation.submit(intent_path, response_path=response_path)
        except Exception as exc:
            logger.error("Super Simulation 结果未决 run_id=%s batch_id=%s error=%s",
                         run_id, batch_id, failure_detail(exc))
            self.runs.save_super(
                run.with_execution(
                    run.execution.unknown(
                        "platform_simulation_outcome_requires_reconciliation"
                    )
                )
            )
            emit_execution_event(
                context,
                "super.simulation_outcome_unknown",
                research_id=research_id,
                run_id=run_id,
                batch_id=batch_id,
                simulation_intent_ref=str(intent_path),
            )
            raise
        emit_execution_event(
            context,
            "super.simulation_response_received",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            response_ref=str(response_path),
        )
        try:
            receipt = self.simulation.accept_readback(
                intent_path,
                response,
                receipt_path=run_path.with_name(f"{run_id}_{batch_id}_readback.json"),
            )
        except SimulationReadbackError as exc:
            self.runs.save_super(
                run.with_execution(
                    run.execution.unknown("simulation_response_missing_alpha_readback")
                )
            )
            raise SuperScopeError("Super simulation readback is incomplete") from exc
        logger.info("Super 进入结果审核 run_id=%s batch_id=%s", run_id, batch_id)
        return self.completion.complete(
            run,
            intent_path=intent_path,
            response=response,
            receipt=receipt,
            execution_context=context,
        )
