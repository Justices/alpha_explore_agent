"""Common PostgreSQL profile step identity, governed decision and atomic publication ports."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.application.database_model import ProfileReplay
from alpha_research.application.task_configuration import model_for_roles
from alpha_research.state.fingerprint import fingerprint_json


def profile_configuration(request, snapshot):
    profile = model_for_roles(snapshot, request.lead, request.executor)
    return {"model": profile, "model_governance": snapshot["config"]["model_governance"]}


def profile_position(item, target, model):
    return {**item, "position_key": item["item_id"], "packet_no": item["pack"],
            "profile_key_sha": fingerprint_json(item["key"]), "item_sha": fingerprint_json(item),
            "input_sha": item["input_sha256"], "expected_sha": item["expected"],
            "target_id": target["target_id"], "input_id": target["input_id"],
            "model_contract_sha256": model["sha256"]}


class ProfileDecisions:
    def __init__(self, configuration, calls, reader, invoke):
        self._replay = ProfileReplay(reader, configuration)
        self._config, self._calls, self._invoke = configuration, calls, invoke

    def _evaluate(self, grant, item, request, *, position):
        with self._calls(configuration=self._config) as calls:
            return calls.evaluate(grant, item, request, position=position, invoke=self._invoke)

    def bind(self, grant, step, replay):
        return ProfileDecision(self._replay if replay else self._evaluate, grant, step)


class ProfileDecision:
    def __init__(self, evaluate, grant, step):
        self._evaluate, self.grant, self.step = evaluate, grant, step

    def decide(self, task, context):
        grant = self.grant
        identity = DecisionIdentity.for_research("profile:" + grant.task_id)
        request = DecisionRequest.create(task, context, identity=identity)
        item = {"research_id": grant.research_id, "launch_id": grant.launch_id,
                "execution_id": None, "item_id": self.step["item_id"]}
        position = self.step["position_key"]
        decision, call_id = self._evaluate(grant, item, request, position=position)
        return {"decision": decision, "call_id": call_id, "research_id": grant.research_id}
