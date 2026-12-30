"""Validate a new research admission before the database transaction starts."""

from typing import Protocol
from uuid import UUID

from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.qualification.pool import policy_selection

from alpha_research.agents.governance import validate_policy
from alpha_research.application.research_requests import ResolvedResearch, regular_campaign_id
from alpha_research.domain.requests import OptimizationRequest, RegularRequest, SuperRequest, request_record
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskRegistration, required_id
from alpha_research.domain.tasks import task_display_name
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.domain.optimization import source_properties_digest
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.workflows.optimization.source import validate_source_details


class RegistrationPort(Protocol):
    def register(self, admission: TaskRegistration) -> dict: ...


def register_research(store: RegistrationPort, resolved: ResolvedResearch, *, operation_id: str,
                      workspace_id: UUID, slots: int, configuration: dict, governance: dict,
                      layout="isolated", task_name=None, source_details=None, admission=None):
    """Accept a fresh resolved request. Continuations must use the original stored task."""
    if not isinstance(resolved, ResolvedResearch):
        raise ValueError("Invalid new research registration")
    request = resolved.request
    if (not isinstance(request, (RegularRequest, SuperRequest, OptimizationRequest))
            or not isinstance(workspace_id, UUID) or layout not in {"isolated", "shared"}
            or type(slots) is not int or not 1 <= slots <= MAX_SLOTS
            or not isinstance(configuration, dict) or not configuration):
        raise ValueError("Invalid new research registration")
    campaign_id = None
    region, source_type = request.region, None
    policy = validate_policy(governance)
    if isinstance(request, RegularRequest):
        if request.diagnosis_id is not None or request.remedy_id is not None or request.allow_remedy_round_overrun:
            raise ValueError("新研究尚不支持绑定原研究的诊断、补救或超轮次授权")
        if request.mode == "field_prestudy":
            raise ValueError("Prestudy requires separate plan admission")
        if request.dataset_ids and len(set(request.dataset_ids)) != len(request.dataset_ids):
            raise ValueError("Duplicate Dataset")
        if request.mode == "campaign":
            campaign_id = regular_campaign_id(request)
            if resolved.research_id != "regular:campaign:" + campaign_id:
                raise ValueError("Campaign request identity mismatch")
        if request.mode == "batch" and request.max_batches not in (None, 1):
            raise ValueError("Single batch limit changed")
    if isinstance(request, OptimizationRequest):
        source_type, region = validate_source_details(source_details, request.source_alpha_id, request.region)
    elif source_details is not None:
        raise ValueError("Only optimization accepts an existing Alpha")
    spec = {
        "operation_id": required_id(operation_id), "workspace_id": str(workspace_id), "layout": layout,
        "task_name": task_display_name(task_name) if task_name is not None else None,
        "slots": slots, "contract_version": RESEARCH_CONTRACT_VERSION,
        "business_research_id": required_id(resolved.research_id), "campaign_id": campaign_id,
        "region": region, "source_type": source_type,
    }
    if admission is not None:
        refuse_inline_secrets(admission)
        spec["admission"] = admission
    config = dict(configuration)
    if request.goal_criteria is not None:
        spec["goal_policies"] = policy_selection(ResearchPolicySnapshot.capture(config).configuration)
    if source_details is not None:
        config = {"configuration": config, "optimization_source": source_details,
                  "configuration_sha": fingerprint_json(config), "properties_sha": source_properties_digest(source_details)}
    refuse_inline_secrets(config)
    return store.register(TaskRegistration(spec, request_record(request), config, policy))
