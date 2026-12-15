"""Build workflow objects once from explicit infrastructure dependencies."""

from pathlib import Path
from alpha_research.domain.requests import RegularRequest, SuperRequest
from alpha_research.application.regular_composition import build_campaign_execution
from alpha_research.application.workflow_composition import (
    build_super_run_runner,
    build_optimization_run_runner,
)
from alpha_research.workflows.iteration import IterationRunner
from alpha_research.workflows.regular.case_runner import CaseRunner
from alpha_research.workflows.regular.workflow import RegularWorkflow
from alpha_research.workflows.super_alpha.workflow import SuperWorkflow
from alpha_research.workflows.optimization.workflow import OptimizationWorkflow


class ResearchWorkflowFactory:
    def __init__(self, root, config, gateway, model, *, stop_signals):
        self.root = Path(root).resolve()
        self.config = config
        self.gateway = gateway
        self.model = model
        self.stop_signals = stop_signals

    def create(
        self,
        research,
        *,
        batches=None,
        campaigns=None,
        recovery=None,
        in_flight=None,
        execution_context=None,
        simulation_budget=None,
    ):
        root, config, gateway = self.root, self.config, self.gateway
        request = research.request
        if (
            isinstance(request, RegularRequest)
            and request.mode == "campaign"
            and campaigns is None
        ):
            campaigns = build_campaign_execution(batches, gateway)
        if isinstance(request, RegularRequest):
            if batches is None:
                raise ValueError("Regular execution services are unavailable")
            workflow = RegularWorkflow(
                campaigns=campaigns,
                cases=CaseRunner(
                    batches=batches,
                    decisions=batches.decisions,
                    cases=batches.preparation.cases,
                    stop_flag=self.stop_signals,
                )
                if request.mode == "case"
                else None,
                batches=batches,
                recovery=recovery,
                execution_context=execution_context,
            )
        elif isinstance(request, SuperRequest):
            iterations = None
            if research.recovery is None:
                runs = build_super_run_runner(
                    gateway,
                    self.model,
                    config,
                    root,
                    stop_flag=self.stop_signals,
                    in_flight=in_flight,
                    simulation_budget=simulation_budget,
                )
                iterations = IterationRunner(
                    root,
                    stop_flag=self.stop_signals,
                    execution_context=execution_context,
                    run_one=lambda _number, research_id: runs.execute(
                        region=request.region,
                        objective=request.objective,
                        delay=request.delay,
                        research_id=research_id,
                        execution_context=execution_context,
                    ),
                )
            workflow = SuperWorkflow(iterations=iterations, recovery=recovery)
        else:
            iterations = None
            if research.recovery is None:
                runs = build_optimization_run_runner(
                    gateway,
                    self.model,
                    config,
                    root,
                    stop_flag=self.stop_signals,
                    in_flight=in_flight,
                    simulation_budget=simulation_budget,
                )
                iterations = IterationRunner(
                    root,
                    stop_flag=self.stop_signals,
                    execution_context=execution_context,
                    run_one=lambda _number, research_id: runs.execute(
                        alpha_id=request.source_alpha_id,
                        objective=request.objective,
                        region=request.region,
                        research_id=research_id,
                        execution_context=execution_context,
                    ),
                )
            workflow = OptimizationWorkflow(iterations=iterations, recovery=recovery)
        return workflow
