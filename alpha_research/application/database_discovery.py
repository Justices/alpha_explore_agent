"""Admit independent discovery against a frozen catalog, then publish each model step atomically."""

from types import SimpleNamespace

from alpha_research.agents.governance import ModelCallPolicy
from alpha_research.agents.registry import assert_live_model_routes
from alpha_research.application.database_profile_steps import ProfileDecision, profile_configuration, profile_position
from alpha_research.application.research_cognition import ResearchCognition
from alpha_research.domain.profile_build import ProfilePlanConflict, operation_id
from alpha_research.integrations.model.prompt_layout import PROMPT_LAYOUT_VERSION
from alpha_research.integrations.model.prompts import KNOWLEDGE_POLICY, TASK_INSTRUCTIONS
from alpha_research.knowledge.cognition_discovery import sample_context
from alpha_research.knowledge.direction_discovery import ResearchDirectionDiscovery
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.research_pattern_discovery import ResearchPatternDiscovery
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import canonical_json_text, fingerprint_json


DIRECTIONS = "discover_research_directions_v2"
PATTERNS = "discover_research_patterns_v1"


def _contract(request, snapshot):
    roles = SimpleNamespace(lead=request["lead"], executor=request["executor"])
    config = profile_configuration(roles, snapshot)
    refuse_inline_secrets(config)
    assert_live_model_routes(config["model"])
    policy = ModelCallPolicy(config["model_governance"])
    tasks = [DIRECTIONS, PATTERNS] if request["include_signal_patterns"] else [DIRECTIONS]
    if policy.model_call_limit and policy.model_call_limit < len(tasks):
        raise ProfilePlanConflict("研究认知超出模型调用额度")
    digest = fingerprint_json({"config": config, "instructions": {t: TASK_INSTRUCTIONS[t] for t in tasks},
                               "knowledge_policy": KNOWLEDGE_POLICY, "prompt_layout": PROMPT_LAYOUT_VERSION})
    return config, {"sha256": digest, "budget": {"max_model_calls": len(tasks),
                                                "max_reported_tokens": policy.reported_token_limit or 2**60}}


def _spec(stage, plan, context, parent=None):
    target = plan["targets"][0]
    key = KnowledgeKey.from_evidence(plan["sources"][target["source"]], stage, plan["plan_id"])
    item = dict(stage=stage, item_id=fingerprint_json([plan["plan_id"], stage]), key=key.payload(), pack=1,
                action="BUILD", depends_on=[parent] if parent else [], expected=None, input_sha256=fingerprint_json(context))
    return profile_position(item, target, plan["model"])


def admit_discovery(store, payload, snapshot, workspace_id):
    request = {"include_signal_patterns": False, **payload}
    if (set(request) != {"workflow", "operation_id", "region", "delay", "universe", "dataset_id", "maximum",
                         "lead", "executor", "allow_model_call", "include_signal_patterns"}
            or request["workflow"] != "research_cognition" or request["allow_model_call"] is not True
            or type(request["include_signal_patterns"]) is not bool):
        raise ValueError("研究认知需要明确的模型调用授权和 Dataset 目标")
    op = operation_id(request["operation_id"])
    config, contract = _contract(request, snapshot)
    with store.planning(op) as source:
        plan = source.load()
        if plan:
            if plan["request"] != request or plan.get("model") != contract:
                raise ProfilePlanConflict("研究认知请求或模型契约与原任务不一致")
        else:
            scope = {k: request[k] for k in ("region", "delay", "universe")}
            dataset = request["dataset_id"]
            part = source.fields(scope, dataset)
            part.update(scope=scope, cognition_schema_version=3)
            part["evidence"]["retained"] = True
            context = sample_context(part, maximum=request["maximum"])
            if not context["members"]:
                raise ValueError("研究认知缺少可用字段")
            ref = "fields/" + dataset
            target = dict(source=ref, target_id=fingerprint_json([ref, dataset]), dataset_id=dataset, input_id=source.refs[ref])
            plan = dict(kind="profile", workflow="research_cognition", plan_id=op, status="READY", model=contract,
                        configuration_sha=fingerprint_json(config), request=request, targets=[target],
                        sources={ref: part["evidence"]}, expansions=[])
            first = _spec("research_directions", plan, context)
            plan["items"] = [first]
            if request["include_signal_patterns"]:
                plan["expansions"].append(dict(depends_on=first["position_key"], target_id=target["target_id"]))
            plan = source.save(plan)
        command = dict(request, plan_id=op, profile_plan_id=op, plan_sha256=plan["state_sha256"], accept_partial=False)
        return source.accept(command, config, workspace_id)


class _Discovery:
    def __init__(self, plan, partition, state, calls, invoke, check_stop):
        self.plan, self.partition, self.state = plan, partition, state
        self.calls, self.invoke, self.check_stop = calls, invoke, check_stop
        self.receipts = []

    def field_partition(self, **kwargs):
        return self.partition

    def decide(self, task, context):
        spec = self.plan["items"][0]
        if task == PATTERNS and self.plan["expansions"]:
            self.finish()
            parent = spec["position_key"]
            spec = _spec("research_patterns", self.plan, context, parent)
            saved = self.state.store.expand(self.state.grant, parent, {"items": [spec]})
            if saved["items"] != [spec]:
                raise ProfilePlanConflict("研究方向的派生清单不一致")
        elif task != DIRECTIONS:
            raise ProfilePlanConflict("未授权的研究认知阶段")
        self.check_stop()
        if fingerprint_json(context) != spec["input_sha"]:
            raise ProfilePlanConflict("研究认知输入与冻结字段不一致")
        step = self.state.progress(self.plan, spec)
        if step["state"] == "PENDING":
            step = self.state.checkpoint(spec, step, "INPUT_FROZEN")
        replay = step["state"] != "INPUT_FROZEN"
        decision = ProfileDecision(self.calls, self.state.grant, step, replay, self.invoke).decide(task, context)
        if not replay:
            step = self.state.checkpoint(spec, step, "DECISION_RECORDED")
        self.spec, self.step, self.call_id = spec, step, decision["call_id"]
        self.records = []
        return decision

    def publish(self, key, record, *, expected):
        self.records.append(dict(canonical=canonical_json_text(record), key=canonical_json_text(key.payload()),
                                 expected=expected))
        return {"status": "STAGED"}

    def finish(self):
        if self.step["state"] in ("PUBLISHED", "REUSED"):
            receipt = self.step["receipt"]
        else:
            self.check_stop()
            key = KnowledgeKey(**self.spec["key"])
            body = dict(lineage={"call_id": self.call_id}, records=self.records, contract="research_discovery_v1")
            record = proposal(key, self.partition["evidence"], body, "model-discovery")
            if self.step["state"] == "DECISION_RECORDED":
                self.state.checkpoint(self.spec, self.step, "PROPOSAL_READY", proposal_sha256=fingerprint_json(record))
            receipt = self.state.publish(key, record, expected=None)
        if receipt["status"] == "CONFLICT" or any(row["status"] == "CONFLICT" for row in receipt["publications"]):
            raise ProfilePlanConflict("研究认知提案与当前版本冲突")
        self.receipts.append(receipt)


def run_discovery(plan, rows, snapshot, state, calls, invoke, check_stop):
    request = plan["request"]
    config, contract = _contract(request, snapshot)
    if contract != plan["model"]:
        raise ProfilePlanConflict("研究认知模型契约已变更")
    ref = plan["targets"][0]["source"]
    evidence = plan["sources"][ref]
    partition = dict(evidence=evidence, scope=evidence["scope"], rows=rows[ref],
                     snapshot_sha256=evidence["sha256"], cognition_schema_version=3)
    with calls(configuration=config) as decisions:
        run = _Discovery(plan, partition, state, decisions, invoke, check_stop)
        use_case = ResearchCognition(run, ResearchDirectionDiscovery(run), run,
                                     pattern_discovery=ResearchPatternDiscovery(run), knowledge=state.store)
        use_case.discover_and_publish(**partition["scope"], dataset_id=request["dataset_id"], maximum=request["maximum"],
                                      include_signal_patterns=request["include_signal_patterns"])
        run.finish()
        return {"receipts": run.receipts}
