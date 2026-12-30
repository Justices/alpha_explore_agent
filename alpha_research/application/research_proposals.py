"""Construct and independently review proposals from one frozen database dispatch."""

from itertools import groupby

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.expressions.economic_review import component_inventory, validate_review
from alpha_research.expressions.super_alpha import validate_super_expressions
from alpha_research.expressions.validator import Parser, walk, expression_fields
from alpha_research.knowledge.research_hint_projection import project_research_hints, valid_knowledge_refs
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.simulation.settings import simulation_payload
from alpha_research.workflows.native_review import construct_reviewed_native, review_native
from alpha_research.workflows.optimization.source import validate_experiment
from alpha_research.workflows.regular.batch_feedback import packet_feedback, request_key
from alpha_research.workflows.regular.contracts import production_runner_variant
from alpha_research.workflows.regular.field_pipeline.common import pack_signal_families


# Independent of the simulation packet size and structural comparison limits.
SIGNAL_REVIEW_PACKET_SIZE = 8


def regular_proposal(decisions, request, facts, settings, *, fields, evidence, remaining,
                     prior=None, planned=(), knowledge=None):
    core = [row["id"] for row in fields]
    # Already frozen calls without a history section retain their exact input.
    if prior is not None or knowledge is not None:
        evidence = {key: evidence[key] for key in core if key in evidence}
    context = {"objective": request["objective"], "scope": settings,
               "research_type": "PPA" if facts["ppa"] else "REGULAR", "dataset_id": facts["dataset_id"],
               "core_fields": core, "fields": fields, "operator_catalog": facts["operators"],
               "probe_results": evidence, "remaining_simulations": remaining}
    if knowledge is not None:
        context.update(probe_results={}, field_profiles=evidence,
                       research_knowledge=project_research_hints(knowledge, set(core)),
                       research_knowledge_policy="Field profiles and research knowledge are optional inferences. "
                       "Do not treat them as measurements, platform rules or permission to use other fields.")
    history = packet_feedback(prior, core, settings) if prior else None
    proposal = decisions.decide("construct_batch", {**context, "prior_campaign_findings": history}
                                if history else context).decision
    rows = proposal["variants"]
    if not isinstance(rows, list) or (not rows and not proposal.get("reason")):
        raise ValueError("An explicit proposal or rejection reason is required")
    variants = [production_runner_variant(proposal, row, facts["dataset_id"], i) for i, row in enumerate(rows, 1)]
    invalid_refs = set()
    for raw, candidate in zip(rows, variants, strict=True):
        research = candidate["research"]
        if "knowledge_refs" in raw or "knowledge_refs" in research:
            refs = raw.get("knowledge_refs", research.get("knowledge_refs"))
            if (refs != research.get("knowledge_refs", refs)
                    or not valid_knowledge_refs(refs, context.get("research_knowledge"))):
                invalid_refs.add(candidate["name"])
            else:
                candidate["research"] = {**research, "knowledge_refs": refs}
        if "comparison" in raw:
            candidate.update(comparison=raw["comparison"], field_id=raw.get("field_id"))
    rejected, approved = [], set()
    families = []
    for family in _selection_units(variants):
        if any(row["name"] in invalid_refs for row in family):
            rejected.append({"expressions": [row["expression"] for row in family],
                             "reason": "knowledge_reference_mismatch"})
        else:
            families.append(family)
    if prior is not None:
        families = list(_novel_families(families, settings, planned, rejected))
    variants = [v for family in families for v in family]
    for index in range(0, len(variants), SIGNAL_REVIEW_PACKET_SIZE):
        candidates = variants[index:index + SIGNAL_REVIEW_PACKET_SIZE]
        inputs = [{**v, "components": component_inventory(v["expression"])} for v in candidates]
        result = decisions.decide("review_signal_expressions", {**context, "variants": inputs})
        for candidate, expected, review in zip(candidates, inputs, result.decision["reviews"], strict=True):
            validated = validate_review(review, expected)
            if validated["verdict"] == "PASS":
                approved.add(candidate["name"])
                candidate["research"]["signal_review"] = {"decision": validated, "model_call_id": result.call_id}
            else:
                rejected.append({"expression": candidate["expression"], "reason": validated["reason"]})
    groups, used = [], set()
    for family in families:
        passed = all(row["name"] in approved for row in family)
        if not passed or (remaining is not None and remaining < len(family)):
            rejected.append({"expressions": [row["expression"] for row in family],
                             "reason": "review_incomplete" if not passed else "expression_budget"})
            continue
        if not groups or len(groups[-1]) + len(family) > GROUP_SIZE:
            groups.append([])
        groups[-1].extend(family)
        for row in family:
            if knowledge is not None:
                used.update(expression_fields(row["expression"]))
            else:  # Old generation checkpoints preserve their original coverage contract.
                used.update(n.value for n, _ in walk(Parser(row["expression"]).parse()) if n.kind == "ident")
        if remaining is not None:
            remaining -= len(family)
    rejected.extend({"field_id": row["id"], "reason": proposal.get("reason") or "no_admitted_expression"}
                    for row in fields if row["id"] not in used)
    return groups, rejected


def _novel_families(families, settings, planned, rejected):
    """Keep complete controls together and do not spend review calls on repeats."""
    seen = set(planned)
    for family in families:
        keys = [request_key(row["expression"], settings) for row in family]
        if len(set(keys)) != len(keys) or seen.intersection(keys):
            rejected.append({"expressions": [row["expression"] for row in family],
                             "reason": "duplicate_request", "request_keys": keys})
            continue
        seen.update(keys)
        yield family


def _selection_units(variants):
    for declared, run in groupby(variants, key=lambda row: "comparison" in row):
        if not declared:
            yield from ([row] for row in run)
            continue
        for family in pack_signal_families(list(run), single_family=True):
            if family[0]["comparison"]["stage"] == "signal":
                yield from ([row] for row in family)
            else:
                yield family


def native_proposal(decisions, request, facts, source, evidence, *, stopped):
    regular = source is not None and source["type"] == "REGULAR"
    workflow = ("optimization_regular" if regular else "optimization_super") if source else "super"
    context = {"request": request, "objective": request["objective"], "region": facts["region"],
               "source": source, "operator_catalog": facts["operators"], "fields": facts["fields"],
               "settings_schema": facts["settings"]["simulation_settings_schema"], **evidence}
    reverse = {value: key for key, value in SETTING_KEYS.items()}

    def canonical(raw):
        normalized = {reverse.get(k, k): v for k, v in raw.items()}
        if len(normalized) != len(raw):
            raise ValueError("Duplicate native setting")
        return normalized

    def construct(feedback):
        task = "optimize_alpha" if source else "construct_super"
        proposal = dict(decisions.decide(task, {**context, **feedback}).decision)
        settings = canonical(source["settings"] if source else proposal["settings"])
        if source and "settings" in proposal and canonical(proposal["settings"]) != settings:
            raise ValueError("Optimization source settings changed")
        if (type(settings.get("delay")) is not int or settings["region"] != facts["region"]
                or request.get("delay") is not None and settings["delay"] != request["delay"]
                or any(settings.get(k) != v for k, v in evidence.get("fixed_settings", {}).items())):
            raise ValueError("Native scope changed")
        if not regular:
            validate_super_expressions(proposal["selection"], proposal["combo"], facts["operators"])
            if not any(row["settings"]["delay"] == settings["delay"] for row in evidence["eligible_alphas"]):
                raise ValueError("No eligible Super inputs at the selected Delay")
        if source and "source_diagnosis" in evidence:
            validate_experiment(proposal, source, evidence)
        prior = evidence.get("prior_optimization_findings" if source else "prior_super_findings")
        if prior and simulation_payload("REGULAR" if regular else "SUPER", settings, proposal) == prior["payload"]:
            raise ValueError("Native iteration repeated the previous simulation")
        proposal["settings"] = settings
        return proposal, settings

    def review(proposal):
        return review_native(decisions, decisions.identity, workflow=workflow, proposal=proposal,
                             settings=proposal["settings"], evidence=context,
                             knowledge_pack={"advisories": evidence.get("advisory_feedback", [])})

    proposal, settings = construct_reviewed_native(construct, review, review_required=True, stopped=stopped)
    parts = ("expression",) if regular else ("selection", "combo")
    research = dict(proposal.get("research") or {})
    research.update({k: proposal[k] for k in ("hypothesis", "rationale", "failure_criterion", "economic_review")})
    if source and "source_diagnosis" in evidence:
        research.update(changes=proposal["changes"], experiment=proposal["experiment"])
    variant = {"name": "candidate", "research": research, **{k: proposal[k] for k in parts}}
    return proposal, settings, variant
