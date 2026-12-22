"""Common PostgreSQL profile step identity, governed decision and atomic publication ports."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.registry import load_role_profile, select_registered_backends
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.state.fingerprint import fingerprint_json


def profile_configuration(request, snapshot):
    profile = select_registered_backends(load_role_profile(), snapshot["registry"], assignments={
        "research_lead": request.lead, "research_executor": request.executor})
    return {"model": profile, "model_governance": snapshot["config"]["model_governance"]}


def profile_position(item, target, model):
    return {**item, "position_key": item["item_id"], "packet_no": item["pack"],
            "profile_key_sha": fingerprint_json(item["key"]), "item_sha": fingerprint_json(item),
            "input_sha": item["input_sha256"], "expected_sha": item["expected"],
            "target_id": target["target_id"], "input_id": target["input_id"],
            "model_contract_sha256": model["sha256"]}


class ProfileDecision:
    def __init__(self, calls, grant, step, replay, invoke):
        self.calls, self.grant, self.step, self.replay, self.invoke = calls, grant, step, replay, invoke

    def decide(self, task, context):
        grant = self.grant
        identity = DecisionIdentity.for_research("profile:" + grant.task_id)
        request = DecisionRequest.create(task, context, identity=identity)
        item = {"research_id": grant.research_id, "launch_id": grant.launch_id,
                "execution_id": None, "item_id": self.step["item_id"]}
        position = self.step["position_key"]
        if self.replay:
            existing = self.calls.lookup(grant.research_id, position)
            if existing["status"] != "OK":
                raise ProfilePlanConflict("原调用尚未成功结算")
        ticket = self.calls.reserve(grant, item, request, position=position)
        if ticket["new_reservation"]:
            try:
                response = self.invoke(request, ticket["call_id"])
            except Exception:
                self.calls.confirm_unknown(ticket, reason="provider response unavailable")
                raise
            self.calls.settle(ticket, response=response)
        saved = self.calls.read(ticket)
        if saved["ticket"]["status"] != "OK":
            raise ProfilePlanConflict("模型调用待核对")
        return {"decision": saved["response"]["result"], "call_id": ticket["call_id"],
                "research_id": grant.research_id}
