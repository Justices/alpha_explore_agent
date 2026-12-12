"""Execute one independent branch of an immutable Optimization source."""

from alpha_research.domain.execution import ExecutionContext

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alpha_research.domain.time import advanced_time
from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.simulation.receipts import SimulationReadbackError
from alpha_research.workflows.iteration import is_stop_requested
from alpha_research.workflows.optimization.aggregate import OptimizationRun
from alpha_research.workflows.optimization.contracts import OptimizationError
from alpha_research.domain.events import emit_execution_event
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class OptimizationRunRunner:
    def __init__(
        self,
        *,
        simulation,
        gateway,
        runs,
        planner,
        completion,
        stop_flag,
        sources,
        branches,
        state_root,
    ):
        self.simulation = simulation
        self.gateway = gateway
        self.runs = runs
        self.planner = planner
        self.completion = completion
        self.stop_flag = stop_flag
        self.sources = sources
        self.branches = branches
        self.state_root = Path(state_root).resolve()

    def execute(
        self,
        *,
        alpha_id,
        objective,
        region=None,
        execution_context=None,
        run_id=None,
        research_id=None,
        expected_dataset=None,
        expected_settings=None,
        ppa_profile=False,
        selection_evidence=None,
        preparation_handoff=None,
    ):
        if not isinstance(objective, str) or not objective.strip():
            raise OptimizationError("optimization objective is required")
        if preparation_handoff is None:
            self.simulation.check_budget()
        run_id = run_id or uuid4().hex
        research_id = research_id or f"optimization:{run_id}"
        context = execution_context or ExecutionContext()
        context.bind_research_identity(research_id)
        logger.info("Optimization 研究开始 run_id=%s", run_id)
        emit_execution_event(
            context,
            "optimization.research_started",
            research_id=research_id,
            run_id=run_id,
            source_alpha_id=alpha_id,
            region=region,
        )
        work_dir = self.state_root / "state" / "research_v1_1" / "optimization"
        intent_path = work_dir / f"{run_id}_simulation_intent.json"
        if intent_path.exists():
            raise OptimizationError(
                "existing optimization simulation must be recovered"
            )
        source = self.sources.resolve(
            alpha_id=alpha_id,
            objective=objective,
            region=region,
            run_id=run_id,
            research_id=research_id,
            expected_settings=expected_settings,
            expected_dataset=expected_dataset,
            execution_context=context,
        )
        resolved = source.materialize()
        source_info, settings = resolved["info"], resolved["settings"]
        identity, _ = self.runs.source_from_ref(source_info["source_ref"])
        now = advanced_time()
        run = self.runs.save_optimization(
            OptimizationRun(
                run_id,
                research_id,
                identity,
                objective,
                json.dumps(
                    settings, ensure_ascii=False, allow_nan=False, sort_keys=True
                ),
                resolved["dataset_id"],
                now,
                now,
            )
        )
        proposed = self.planner.construct(
            source=source,
            objective=objective,
            research_id=research_id,
            run_id=run_id,
            ppa_profile=ppa_profile,
            selection_evidence=selection_evidence,
            execution_context=context,
            preparation_only=preparation_handoff is not None,
            stopped=lambda: is_stop_requested(self.stop_flag),
        )
        proposal = proposed.proposal
        if proposed.duplicate or is_stop_requested(self.stop_flag):
            status = (
                "duplicate_proposal_blocked" if proposed.duplicate else "user_stopped"
            )
            self.runs.save_optimization(run.stop_without_branch(status))
            return {
                "status": status.upper(),
                "workflow": "optimization",
                "run_id": run_id,
                "research_id": research_id,
                "source_alpha_id": alpha_id,
                "proposal_sha256": proposed.proposal_sha256,
                "candidate_definition_sha256": proposed.definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        branch = self.branches.create(
            run=run,
            proposal=proposal,
            proposal_sha256=proposed.proposal_sha256,
            definition_sha256=proposed.definition_sha256,
        )
        emit_execution_event(
            context,
            "optimization.candidate_branch_created",
            research_id=research_id,
            run_id=run_id,
            branch_id=branch.branch_id,
            source_alpha_id=alpha_id,
            branch_ref=self.runs.branch_ref(branch),
        )
        prereg_path = work_dir / f"{run_id}_prereg.json"
        self.runs.write_evidence(
            prereg_path,
            {
                "source": source_info,
                "proposal": proposal,
                "dataset_id": resolved["dataset_id"],
                "settings": settings,
                "registered_at": advanced_time(),
            },
        )
        batch_id = (
            datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
        )
        branch = self.runs.save_branch_outcome(
            branch.with_execution(branch.execution.preregister(batch_id, prereg_path))
        )
        if resolved["family"] == "regular":
            request = {
                "dataset_id": resolved["dataset_id"],
                "label": "production",
                "origin_alpha_id": alpha_id,
                "variants": [
                    {
                        "name": "optimization_candidate",
                        "expression": proposal["expression"],
                        "research": proposed.research,
                    }
                ],
            }
        else:
            request = {
                "selection": proposal["selection"],
                "combo": proposal["combo"],
                "research": proposed.research,
            }
        logger.info("Optimization 定义已锁定并预登记 run_id=%s batch_id=%s", run_id, batch_id)
        if preparation_handoff is not None:
            if not callable(preparation_handoff):
                raise OptimizationError("preparation handoff must be callable")
            manifest = preparation_handoff(
                {
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "request": {**request, "origin_alpha_id": alpha_id},
                    "settings": settings,
                }
            )
            branch = self.runs.save_branch_outcome(
                branch.with_execution(
                    branch.execution.await_authorization(manifest.get("manifest_ref"))
                )
            )
            return {
                **self.completion.result(branch),
                "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
                "manifest": manifest,
            }
        gateway = PlatformCasePort(self.gateway, CaseBinding(run_id, run_id))
        check_cache = getattr(self.gateway, "check_simulation_cache", None)
        if resolved["family"] == "regular" and callable(check_cache):
            check_cache(
                settings=settings,
                expressions=[proposal["expression"]],
                **gateway.binding.parameters,
            )
        if is_stop_requested(self.stop_flag):
            branch = self.runs.save_branch_outcome(
                branch.with_execution(branch.execution.stop())
            )
            return {**self.completion.result(branch), "status": "USER_STOPPED"}
        self.simulation.prepare(
            intent_path,
            workflow="optimization",
            run_id=run_id,
            batch_id=batch_id,
            request=request,
            settings=settings,
        )
        branch = self.runs.save_branch_outcome(
            branch.with_execution(branch.execution.prepare_submission(intent_path))
        )
        emit_execution_event(
            context,
            "optimization.simulation_intent_prepared",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
            branch_id=branch.branch_id,
        )
        context.bind_recovery_target("simulation_intent", intent_path)
        self.simulation.reserve_budget(intent_path)
        branch = self.runs.save_branch_outcome(
            branch.with_execution(branch.execution.begin_submission())
        )
        emit_execution_event(
            context,
            "optimization.simulation_posting",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        try:
            response = self.simulation.submit(
                intent_path, response_path=work_dir / f"{run_id}_response.json"
            )
        except Exception as exc:
            logger.error("Optimization Simulation 结果未决 run_id=%s batch_id=%s error=%s",
                         run_id, batch_id, failure_detail(exc))
            self.runs.save_branch_outcome(
                branch.with_execution(
                    branch.execution.unknown(
                        "platform_simulation_outcome_requires_reconciliation"
                    )
                )
            )
            emit_execution_event(
                context,
                "optimization.simulation_outcome_unknown",
                research_id=research_id,
                run_id=run_id,
                batch_id=batch_id,
                branch_id=branch.branch_id,
                simulation_intent_ref=str(intent_path),
            )
            raise
        emit_execution_event(
            context,
            "optimization.simulation_response_received",
            research_id=research_id,
            run_id=run_id,
            batch_id=batch_id,
            response_ref=str(response.response_ref),
            response_sha256=response.response_sha256,
        )
        try:
            receipt = self.simulation.accept_readback(
                intent_path,
                response,
                receipt_path=work_dir / f"{run_id}_readback.json",
                source_alpha_id=alpha_id,
            )
        except SimulationReadbackError as exc:
            self.runs.save_branch_outcome(
                branch.with_execution(
                    branch.execution.unknown(
                        "simulation_response_missing_alpha_readback"
                    )
                )
            )
            raise OptimizationError(
                "candidate simulation readback is incomplete"
            ) from exc
        logger.info("Optimization 进入结果审核 run_id=%s batch_id=%s", run_id, batch_id)
        return self.completion.complete(
            branch,
            intent_path=intent_path,
            response=response,
            receipt=receipt,
            execution_context=context,
        )
