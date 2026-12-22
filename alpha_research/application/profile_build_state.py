"""Validate a sealed plan read through the profile service."""

from alpha_research.domain.profile_build import (
    ProfileBuildRequest, ProfilePlanConflict, operation_id, validate_ready_item,
)
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.state.sealed import is_sealed_state


def check_plan(plan, plan_id, digest):
    if (not is_sealed_state(plan) or type(plan.get("schema_version")) is not int or plan["schema_version"] != 2
            or plan["state_sha256"] != digest_value(digest)
            or plan.get("plan_id") != operation_id(plan_id)):
        raise ProfilePlanConflict("画像计划标识或摘要不一致")
    request = ProfileBuildRequest.parse(plan["request"])
    if request.operation_id != plan_id:
        raise ProfilePlanConflict("画像计划与操作标识不一致")
    if plan["status"] in {"READY", "PARTIAL"}:
        validate_ready_item(plan, request)
    return request
