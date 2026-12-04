"""Compose synthetic domain transports for explicit offline rehearsals."""

from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from alpha_research.agents.decisions import DecisionResult
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.errors import ResearchControlError
from alpha_research.state.records import offline_mock_record_scope
from alpha_research.orchestration.execution.mock import (
    DomainMockGateway,
    DomainMockModel,
    DomainMockRecorder,
    DomainMockKnowledge,
)
from alpha_research.application.control.offline import MockWorkflowAdapter


@contextmanager
def mock_domain_boundary(region):
    """Block domain-originated model and knowledge access in the active scope."""

    class RegionRecorder(DomainMockRecorder):
        def invoke(self, request):
            response = super().invoke(request)
            result = response.decision
            if request.task == "construct_super":
                result["settings"]["region"] = region
                result["settings"]["instrument_type"] = "EQUITY"
            return DecisionResult.create(response.identity, response.call_id, result)

    with ExitStack() as stack:
        # ContextVar-scoped provenance protects concurrent workflows from
        # process-wide ResearchRecordStore monkey patches.
        stack.enter_context(offline_mock_record_scope())
        # Regular Dataset review executes its real evidence checks against
        # synthetic prereg, intent, readback and attribution records.
        module = "alpha_research.application.workflow_composition"
        stack.enter_context(patch(module + ".KnowledgeComposition.research", side_effect=DomainMockKnowledge))
        stack.enter_context(patch(module + ".build_model_invocations", RegionRecorder))
        yield


def build_domain_mock_adapter(state_root, task, *, fault=None):
    if task["workflow"] not in ("regular", "super", "optimization"):
        raise ResearchControlError("unsupported domain mock workflow")
    if fault not in (None, "lost-simulation-response"):
        raise ResearchControlError("unsupported domain mock failure injection")
    request = task["request"]
    region, delay = request.get("region"), request.get("delay")
    if not isinstance(region, str) or not region.strip() or delay != 1:
        raise ResearchControlError("domain mock requires explicit Region and Delay 1")
    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["scope"]["region"] = region
    cfg["scope"]["delay"] = 1
    gateway = DomainMockGateway(
        region,
        request.get("alpha_id"),
        lost_response=fault == "lost-simulation-response",
        dataset_ids=request.get("dataset_ids"),
        category=request.get("category"),
    )
    if task["workflow"] == "regular":
        from alpha_research.application.regular_composition import build_regular_batch_runner
        from alpha_research.orchestration.execution.regular_rehearsal import (
            RegularRehearsalModel, RegularRehearsalGateway,
        )
        from alpha_research.simulation.budget import SimulationBudget
        gateway = RegularRehearsalGateway(state_root, region=region,
            dataset_ids=request.get("dataset_ids"), category=request.get("category"),
            lost_response=fault == "lost-simulation-response")
        agent = build_regular_batch_runner(gateway, RegularRehearsalModel(), cfg,
            Path(state_root) / "runs", simulation_slots=1,
            simulation_budget=SimulationBudget(state_root, owner=task["task_id"], limit=request.get("max_simulations")))
    else:
        agent = SimpleNamespace(model=DomainMockModel())
    return MockWorkflowAdapter(Path(state_root), cfg, gateway, agent), gateway, agent
