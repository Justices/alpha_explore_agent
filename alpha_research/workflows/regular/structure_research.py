"""Capture a Dataset relationship plan and admit baseline/mechanism/control families."""
import copy
import hashlib
import json

from alpha_research.expressions.relationships import RELATIONSHIP_TEXT, SIGNAL_TEXT
from alpha_research.domain.signal_variants import STANDALONE_POLICY
from alpha_research.qualification.ppa import PPA_MAX_FIELDS, PPA_MAX_OPERATORS
from alpha_research.expressions.structure import structure_fingerprint
from alpha_research.expressions.validator import validate
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.contracts import has_complete_runner_research
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_catalog import _field_summaries, optional_field_metadata
from alpha_research.workflows.regular.signal_research import prepare_signal_variants, validate_signal_progress
from alpha_research.workflows.regular.field_diagnostics import (
    prepare_field_diagnostics, load_field_diagnostics, project_field_diagnostics,
)
from alpha_research.workflows.regular.semantic_analysis import prepare_semantics, load_semantics, PROFILE_CONTRACT
from alpha_research.workflows.regular.relationship_graph import (
    prepare_graph, load_graph, compact_profile, validate_hypothesis_graph,
)
from alpha_research.workflows.regular.signal_review import REVIEW_CONTRACT, verify_saved_review
from alpha_research.knowledge.mechanisms import MEMORY_CONTRACT, valid_evaluation_rule, mechanism_key
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.semantic_analysis import semantic_inputs
from alpha_research.workflows.regular.mechanism_history import load_history
from alpha_research.workflows.regular.semantic_evidence import (
    SEMANTIC_CONTRACT, validate_semantic_profile,
)


def validate_plan(plan, fields, *, version=2, ppa=False):
    if not isinstance(plan, dict) or not isinstance(plan.get("relationships"), list):
        raise ResearchError("Dataset structure plan requires relationships")
    if "standalone_policy" in plan and plan["standalone_policy"] != STANDALONE_POLICY:
        raise ResearchError("unknown standalone signal policy")
    unresolved = plan.get("unresolved")
    if (not isinstance(unresolved, list)
            or any(not isinstance(row, str) or not row.strip() for row in unresolved)
            or (not plan["relationships"] and not unresolved)):
        raise ResearchError("unexplored Dataset relationships require a reason")
    ids, anchors = set(), set()
    for row in plan["relationships"]:
        if not isinstance(row, dict):
            raise ResearchError("invalid Dataset relationship")
        names, anchor, name = row.get("field_ids"), row.get("anchor_field"), row.get("id")
        if (not isinstance(names, list) or len(names) < (1 if version == 3 else 2)
                or any(not isinstance(f, str) or f not in fields for f in names)
                or len(names) != len(set(names)) or anchor not in names
                or not isinstance(name, str) or not name.strip() or name in ids
                or anchor in anchors
                or any(not isinstance(row.get(k), str) or not row[k].strip()
                       for k in RELATIONSHIP_TEXT)):
            raise ResearchError("relationship needs unique identity, screened fields and complete alignment evidence")
        if version == 3 and (
                row.get("design") not in ("standalone", "comparison")
                or row.get("expected_sign") not in ("positive", "negative", "conditional")
                or any(not isinstance(row.get(k), str) or not row[k].strip()
                       for k in SIGNAL_TEXT)):
            raise ResearchError("signal hypothesis needs design, expected sign, horizon and evidence basis")
        if ppa and len(names) > PPA_MAX_FIELDS:
            raise ResearchError("PPA hypothesis exceeds the field limit")
        ids.add(name)
        anchors.add(anchor)
    return plan


def load_plan(context, reference, *, current_only=False):
    path = context.batch_dir / "dataset_structure_plan.json"
    if (not isinstance(reference, dict) or reference.get("ref") != path.name
            or path.is_symlink() or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != reference.get("sha256")):
        raise BatchRecoveryRequired("Dataset structure plan fingerprint changed")
    record = read_json(path)
    if (not isinstance(record, dict) or record.get("dataset_id") != context.dataset_id
            or record.get("research_id") != context.research_id
            or record.get("scope") != context.scope
            or record.get("fields") != context.fields
            or record.get("operator_catalog") != context.operator_catalog):
        raise BatchRecoveryRequired("Dataset structure plan input evidence changed")
    if current_only and (context.field_research_version != 3 or record.get("schema_version") != 6):
        raise BatchRecoveryRequired("legacy Dataset plan cannot continue; original evidence retained")
    if getattr(context, "field_diagnostics_contract", None) is not None:
        diagnostics = load_field_diagnostics(context)
        if record.get("field_diagnostics_sha256") != fingerprint_json(diagnostics):
            raise BatchRecoveryRequired("frozen field diagnostics changed")
    try:
        plan = validate_plan(record.get("plan"), {r["id"] for r in context.fields},
                             version=context.field_research_version,
                             ppa=context.research_type == "PPA")
        if record.get("schema_version") in (3, 4, 5, 6):
            if (context.field_research_version != 3
                    or record.get("semantic_contract") != PROFILE_CONTRACT):
                raise ResearchError("Dataset semantic source binding changed")
            profile = load_semantics(context, record.get("semantic_profile_sha256"))
            if plan.get("semantic_profile") != profile:
                raise ResearchError("frozen plan differs from prior semantic analysis")
            validate_semantic_profile(plan, context.dataset_selection.get("description"),
                                      context.fields, full_pool=True, allow_missing=optional_field_metadata(context))
            if record["schema_version"] in (4, 5, 6):
                graph_sha = record.get("relationship_graph_sha256")
                if not isinstance(graph_sha, str) or len(graph_sha) != 64:
                    raise ResearchError("frozen relationship graph reference is missing")
                graph, _ = load_graph(context, profile, record["semantic_profile_sha256"], graph_sha)
                if plan.get("relationship_graph") != graph:
                    raise ResearchError("frozen plan differs from its field relationship graph")
                validate_hypothesis_graph(plan, graph)
            if record["schema_version"] in (5, 6):
                if plan.get("signal_review_contract") != REVIEW_CONTRACT:
                    raise ResearchError("frozen economic review contract is missing")
            if record["schema_version"] == 6:
                if plan.get("mechanism_memory_contract") != MEMORY_CONTRACT:
                    raise ResearchError("frozen mechanism memory contract is missing")
                source_sha = fingerprint_json(semantic_inputs(context))
                for row in plan["relationships"]:
                    if ("evaluation_rule" not in row
                            or not valid_evaluation_rule(row["evaluation_rule"], row["design"])
                            or row.get("mechanism_key") != mechanism_key(row, context.dataset_id, source_sha)):
                        raise ResearchError("frozen hypothesis identity or evaluation rule changed")
                load_history(context, record.get("mechanism_history_sha256"))
        elif record.get("schema_version") == 2:
            description = context.dataset_selection.get("description")
            if (context.field_research_version != 3
                    or record.get("semantic_contract") != SEMANTIC_CONTRACT
                    or record.get("dataset_description") != description):
                raise ResearchError("Dataset semantic source binding changed")
            validate_semantic_profile(plan, description, context.fields)
        elif record.get("schema_version") != 1 or "semantic_profile" in plan:
            raise ResearchError("unknown or inconsistent Dataset structure plan schema")
        return plan
    except ResearchError as exc:
        raise BatchRecoveryRequired("saved Dataset structure plan is invalid") from exc


def prepare_plan(context, decisions, identity, reference=None, *, stopped=lambda: False,
                  prepare_history_fn=None, standalone_policy=STANDALONE_POLICY):
    if context.field_research_version != 3:
        raise BatchRecoveryRequired("legacy field research cannot continue; original evidence retained")
    path = context.batch_dir / "dataset_structure_plan.json"
    if path.is_symlink():
        raise BatchRecoveryRequired("Dataset structure plan path is symlinked")
    # A crash after capturing the decision but before publishing the empty
    # queue must reuse it, with the same input binding and no new model call.
    if reference is None and path.exists():
        reference = {"ref": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    if reference is not None:
        plan = load_plan(context, reference, current_only=True)
        if plan.get("standalone_policy") != standalone_policy:
            raise BatchRecoveryRequired("standalone policy differs from the frozen structure plan")
        return plan, reference
    variant_policy = {"standalone_policy": standalone_policy} if standalone_policy is not None else {}
    diagnostics = prepare_field_diagnostics(context)
    description = context.dataset_selection.get("description")
    profile, profile_sha = prepare_semantics(context, decisions, identity, stopped=stopped)
    graph, graph_sha = prepare_graph(context, decisions, identity, profile, profile_sha, stopped=stopped)
    if not callable(prepare_history_fn):
        raise BatchRecoveryRequired("mechanism history provider is not configured")
    history, history_sha = prepare_history_fn(context)
    if stopped():
        raise ResearchError("stopped before hypothesis planning")
    # Only new Campaign inputs carry this evidence. Never change a frozen request on replay.
    recent = {field for item in context.prior_research if isinstance(item, dict)
              and item.get("dataset_id") == context.dataset_id
              for field in item.get("previous_anchor_fields", [])}
    coverage = {}
    if recent:
        coverage["anchor_exploration"] = {
            "recently_selected": sorted(recent.intersection(field["id"] for field in context.fields)),
            "instruction": (
                "Review the full fixed pool. Prioritize distinct, economically supported hypotheses "
                "on fields outside the recently selected anchors, including justified single-field "
                "signals. Revisit an anchor only for a materially different mechanism or new evidence. "
                "Do not fill a quota, invent mechanisms, or treat unselected fields as negative evidence."
            ),
        }
    decision = decisions.decide("plan_dataset_structures", {
        **coverage, **variant_policy,
        "objective": context.objective, "dataset_id": context.dataset_id,
        "dataset_description": context.dataset_selection.get("description"),
        "scope": context.scope, "fields": _field_summaries(context.fields),
        **project_field_diagnostics(context),
        "operator_catalog": context.operator_catalog,
        "prior_campaign_findings": context.prior_research,
        "research_type": context.research_type,
        **({"ppa_expression_limits": {"operators": PPA_MAX_OPERATORS, "fields": PPA_MAX_FIELDS}}
           if context.research_type == "PPA" else {}),
        "signal_research_version": 3,
        **({"optional_cognition": context.optional_cognition,
            "optional_cognition_instruction": "Advisory only; validate hypotheses against captured field and relationship evidence."}
           if (getattr(context, "optional_cognition", None) or {}).get("items") else {}),
        "semantic_contract": PROFILE_CONTRACT,
        **({"field_metadata_policy": context.field_metadata_policy} if optional_field_metadata(context) else {}),
        "semantic_profile": compact_profile(profile),
        "relationship_graph": graph, "mechanism_history": history,
        "mechanism_memory_contract": MEMORY_CONTRACT,
        "semantic_requirements": (
            "Use the already validated semantic_profile and relationship_graph as source evidence. "
            "Do not regenerate either. Every hypothesis must include field_usage for exactly its field_ids "
            "and graph_edge_ids: a connected subgraph of cited edge IDs for every multi-field mechanism, "
            "or [] for a standalone single-field hypothesis. Do not cite incompatible relationships. "
            "Unknown attributes remain unknown. State unresolved mechanisms and coverage limits; "
            "never equate metadata with a directional signal. Missing supplementary data alone "
            "must not prevent an otherwise executable hypothesis; use explicit conditional assumptions "
            "and falsification. A missing source excerpt is not evidence of no signal."
        ),
    }, identity=identity)
    plan = validate_plan(decision.decision, {r["id"] for r in context.fields},
                         version=context.field_research_version,
                         ppa=context.research_type == "PPA")
    if any(key in plan for key in ("standalone_policy", "semantic_profile", "relationship_graph", "signal_review_contract",
                                   "mechanism_memory_contract")):
        raise ResearchError("hypothesis planner must not replace prior semantic or graph analysis")
    plan = {**plan, **variant_policy, "semantic_profile": profile, "relationship_graph": graph,
            "signal_review_contract": REVIEW_CONTRACT,
            "mechanism_memory_contract": MEMORY_CONTRACT}
    validate_semantic_profile(plan, description, context.fields, full_pool=True,
                              allow_missing=optional_field_metadata(context))
    validate_hypothesis_graph(plan, graph)
    source_sha = fingerprint_json(semantic_inputs(context))
    for row in plan["relationships"]:
        if "evaluation_rule" not in row or not valid_evaluation_rule(row["evaluation_rule"], row["design"]):
            raise ResearchError("hypothesis requires a valid predeclared evaluation_rule or explicit null")
        row["mechanism_key"] = mechanism_key(row, context.dataset_id, source_sha)
    atomic_write_json(path, {
        "schema_version": 6, "dataset_id": context.dataset_id,
        **({"field_diagnostics_sha256": fingerprint_json(diagnostics)} if diagnostics is not None else {}),
        "semantic_contract": PROFILE_CONTRACT,
        "semantic_profile_sha256": profile_sha,
        "relationship_graph_sha256": graph_sha,
        "mechanism_history_sha256": history_sha,
        "research_id": context.research_id, "scope": context.scope,
        "fields": context.fields, "operator_catalog": context.operator_catalog,
        "model_call_id": decision.call_id, "model_session_id": decision.identity.session_id,
        "plan": plan,
    })
    return plan, {"ref": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def prepare_variants(proposed, field_id, plan, context, catalog, operators, seen, *, baseline_only=False):
    """An incomplete comparison family is rejected before any member is published."""
    if context.field_research_version == 3:
        if baseline_only:
            raise ResearchError("signal research cannot publish a failed-family fallback")
        return prepare_signal_variants(proposed, field_id, plan, context, catalog, operators, seen)
    relationship = next((r for r in plan["relationships"] if r["anchor_field"] == field_id), None)
    if baseline_only and len(proposed) != 1:
        raise ResearchError("baseline fallback must contain one reference expression")
    if relationship and not baseline_only and len(proposed) != 3:
        raise ResearchError("planned relationship requires baseline, mechanism and control, in that order")
    accepted, local_seen, shapes = [], set(seen), set()
    for index, item in enumerate(proposed):
        if not isinstance(item, dict) or not has_complete_runner_research(item.get("research")):
            raise ResearchError("structure variant requires complete pre-backtest research")
        item = copy.deepcopy(item)
        expression = item.get("expression")
        if (not isinstance(expression, str) or not expression.strip() or expression in local_seen
                or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
            raise ResearchError("structure expression is missing or repeated")
        stage = ("baseline", "mechanism", "control")[index] if relationship else "baseline"
        expected = set(relationship["field_ids"]) if stage != "baseline" else {field_id}
        item["research"].pop("relationship_evidence", None)
        if stage != "baseline":
            item["research"]["relationship_evidence"] = {
                **{k: relationship[k] for k in RELATIONSHIP_TEXT},
                "expression": expression, "dataset_id": context.dataset_id,
                "field_ids": sorted(expected),
            }
        verdict = validate(expression, context.dataset_id, catalog, operators,
            operator_definitions=context.operator_catalog, ppa=context.research_type == "PPA",
            relationship_evidence=item["research"].get("relationship_evidence"))
        if verdict["verdict"] != "PASS" or set(verdict["fields"]) != expected:
            raise ResearchError("structure fields or operators rejected: " + json.dumps(verdict["errors"]))
        fingerprint = structure_fingerprint(expression, expected)
        if relationship and fingerprint in shapes:
            raise ResearchError("comparison must change structure, not only windows or constants")
        shapes.add(fingerprint)
        local_seen.add(expression)
        item["comparison"] = {
            "relationship_id": relationship["id"] if relationship else None,
            "stage": stage, "parent_expression": accepted[-1]["expression"] if stage != "baseline" else None,
            "added_component": item["reason"], "structure_fingerprint": fingerprint,
        }
        if baseline_only and relationship:
            item["comparison"]["unresolved_stages"] = ["mechanism", "control"]
        accepted.append(item)
    return accepted


def inspect_structure_plan(context, saved, *, current_only=False):
    """Recheck complete families against the frozen plan before restoring any reader."""
    if current_only and context.field_research_version != 3:
        raise BatchRecoveryRequired("legacy field research cannot continue; original evidence retained")
    if context.field_research_version not in {2, 3}:
        return None
    reference = saved.get("structure_plan")
    if reference is None:
        if (saved.get("variants") or saved.get("groups") or saved.get("generation_complete")
                or saved.get("field_skips")
                or (saved.get("generation_progress") or {}).get("next_field_offset", 0)):
            raise BatchRecoveryRequired("relationship generation is missing its frozen plan")
        return None
    plan = load_plan(context, reference, current_only=current_only)
    if context.field_research_version == 3:
        validate_signal_progress(context, saved, plan)
    from alpha_research.workflows.regular.field_catalog import _catalog
    catalog = _catalog(context.fields, context.dataset_id)
    grouped, seen = {}, set()
    for item in saved.get("variants", []):
        if not isinstance(item, dict) or item.get("field_id") not in catalog:
            raise BatchRecoveryRequired("structure variant is not bound to a screened field")
        grouped.setdefault(item["field_id"], []).append(item)
    for field, variants in grouped.items():
        baseline_only = bool(variants[0].get("comparison", {}).get("unresolved_stages"))
        if baseline_only and not any(row.get("field_id") == field for row in saved.get("field_failures", [])):
            raise BatchRecoveryRequired("incomplete structure family lacks its failure evidence")
        try:
            expected = prepare_variants(variants, field, plan, context, catalog,
                                        set(context.operators), seen, baseline_only=baseline_only)
            if plan.get("signal_review_contract") == REVIEW_CONTRACT:
                for saved_item, expected_item in zip(variants, expected):
                    verify_saved_review(saved_item, expected_item, context)
        except (ResearchError, ValueError, TypeError) as exc:
            raise BatchRecoveryRequired("saved structure family is invalid") from exc
        if expected != variants:
            raise BatchRecoveryRequired("saved structure contract or comparison lineage changed")
        seen.update(item["expression"] for item in variants)
    return plan
