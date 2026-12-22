"""Construct and independently review proposals from one frozen database dispatch."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest, DecisionResult
from alpha_research.expressions.economic_review import component_inventory, validate_review
from alpha_research.expressions.super_alpha import validate_super_expressions
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.workflows.native_review import construct_reviewed_native, review_native
from alpha_research.workflows.regular.contracts import platform_settings, production_runner_variant
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver


class BatchDecisions:
    def __init__(self, worker, grant, batch, business_id, invoke):
        self.worker, self.grant, self.batch = worker, grant, batch
        self.identity = DecisionIdentity.for_research(business_id, dataset_id=batch.get("dataset_id"))
        self._invoke = invoke
        self._counts = {}

    def invoke(self, request):
        task = request.task
        self._counts[task] = self._counts.get(task, 0) + 1
        position = f"{self.batch['batch_id']}:{task}:{self._counts[task]}"
        decision, call_id = self.worker.decision(self.grant, self.batch, request, position=position, invoke=self._invoke)
        return DecisionResult.create(self.identity, call_id, decision)

    def decide(self, task, context, *, identity=None):
        return self.invoke(DecisionRequest.create(task, context, identity=identity or self.identity))


def regular_settings(config, objective, decisions, batch, facts, *, diagnostic=False):
    resolver = RegularScopeResolver(gateway=None, config=config, decisions=decisions)
    resolver.validate_policy()
    resolver.validate_authorization()
    scope = {k: batch[k] for k in ("region", "universe", "delay", "dataset_id")}
    effective = resolver.resolve(objective, scope, options=facts["settings"], dataset_id=scope["dataset_id"],
                                 identity=decisions.identity, diagnostic_only=diagnostic)
    return platform_settings(effective, probe=diagnostic)


def regular_proposal(decisions, request, facts, settings, *, fields, evidence, remaining):
    context = {"objective": request["objective"], "scope": settings,
               "research_type": "PPA" if facts["ppa"] else "REGULAR", "dataset_id": facts["dataset_id"],
               "core_fields": [row["id"] for row in fields], "fields": fields, "operator_catalog": facts["operators"],
               "probe_results": evidence, "remaining_simulations": remaining}
    proposal = decisions.decide("construct_batch", context).decision
    rows = proposal["variants"]
    if not isinstance(rows, list) or (not rows and not proposal.get("reason")):
        raise ValueError("An explicit proposal or rejection reason is required")
    variants = [production_runner_variant(proposal, row, facts["dataset_id"], i) for i, row in enumerate(rows, 1)]
    selected = []
    for index in range(0, len(variants), 8):
        candidates = variants[index:index + 8]
        inputs = [{**v, "components": component_inventory(v["expression"])} for v in candidates]
        result = decisions.decide("review_signal_expressions", {**context, "variants": inputs})
        for candidate, expected, review in zip(candidates, inputs, result.decision["reviews"], strict=True):
            validated = validate_review(review, expected)
            if validated["verdict"] == "PASS":
                candidate["research"]["signal_review"] = {"decision": validated, "model_call_id": result.call_id}
                selected.append(candidate)
    return selected[:remaining]


def native_proposal(decisions, request, facts, source, evidence):
    regular = source is not None and source["type"] == "REGULAR"
    workflow = ("optimization_regular" if regular else "optimization_super") if source else "super"
    context = {"request": request, "objective": request["objective"], "region": facts["region"],
               "source": source, "operator_catalog": facts["operators"], "fields": facts["fields"],
               "settings_schema": facts["settings"]["simulation_settings_schema"], **evidence}
    reverse = {value: key for key, value in SETTING_KEYS.items()}

    def construct(feedback):
        task = "optimize_alpha" if source else "construct_super"
        proposal = decisions.decide(task, {**context, **feedback}).decision
        settings = source["settings"] if source else proposal["settings"]
        settings = {reverse.get(k, k): v for k, v in settings.items()}
        if settings["region"] != facts["region"] or (
                request.get("delay") is not None and settings["delay"] != request["delay"]):
            raise ValueError("Native scope changed")
        if not regular:
            validate_super_expressions(proposal["selection"], proposal["combo"], facts["operators"])
        proposal["settings"] = settings
        return proposal, settings

    def review(proposal):
        return review_native(decisions, decisions.identity, workflow=workflow, proposal=proposal,
                             settings=proposal["settings"], evidence=context,
                             knowledge_pack={"advisories": evidence.get("advisory_feedback", [])})

    proposal, settings = construct_reviewed_native(construct, review, review_required=True)
    parts = ("expression",) if regular else ("selection", "combo")
    research = dict(proposal.get("research") or {})
    research.update({k: proposal[k] for k in ("hypothesis", "rationale", "failure_criterion", "economic_review")})
    variant = {"name": "candidate", "research": research, **{k: proposal[k] for k in parts}}
    return proposal, settings, variant
