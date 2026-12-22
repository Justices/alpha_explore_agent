from alpha_research.domain.signal_variants import MAX_REVIEW_VARIANTS
from alpha_research.expressions.relationships import RELATIONSHIP_TEXT
from alpha_research.workflows.regular.signal_review import REVIEW_CONTRACT
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.expressions.relationships import SIGNAL_CONTRACT
from alpha_research.expressions.relationships import SIGNAL_TEXT
from alpha_research.domain.signal_variants import STANDALONE_POLICY
import copy
from alpha_research.workflows.regular.contracts import has_complete_runner_research
import json
from alpha_research.workflows.regular.relationship_graph import select_graph_evidence
from alpha_research.workflows.regular.semantic_evidence import select_semantic_evidence
from alpha_research.expressions.structure import signal_structure_fingerprint
from alpha_research.expressions.structure import structure_fingerprint
from alpha_research.expressions.validator import validate
from alpha_research.workflows.regular.errors import BatchRecoveryRequired

def skipped_field(field):
    return {"field_id": field, "reason": "NO_SELECTED_SIGNAL_HYPOTHESIS"}

def validate_signal_progress(context, saved, plan):
    """An accepted, failed or explicitly unselected field owns each cursor entry."""
    from alpha_research.workflows.regular.field_pipeline.common import field_generation_progress, generation_ranges

    targets = saved.get("target_field_ids")
    if targets != [row["id"] for row in context.fields]:
        raise BatchRecoveryRequired("signal field pool differs from captured inputs")
    progress = saved.get("generation_progress")
    if not isinstance(progress, dict):
        raise BatchRecoveryRequired("signal generation cursor is missing")
    cursor = field_generation_progress(progress, len(targets))["next_field_offset"]
    snapshot = progress.get("feedback_snapshot")
    if snapshot is not None and (
            not isinstance(snapshot, dict)
            or snapshot.get("field_offset") != cursor
            or not isinstance(snapshot.get("observations"), list)
            or len(snapshot["observations"]) > 24):
        raise BatchRecoveryRequired("signal feedback snapshot does not match its generation cursor")
    if snapshot is not None and "mechanism_observations" in snapshot:
        rows = snapshot["mechanism_observations"]
        if (not isinstance(rows, list) or len(rows) > 6
                or any(not isinstance(row, dict) for row in rows)):
            raise BatchRecoveryRequired("invalid incremental mechanism feedback")
    if saved.get("generation_complete") is True and (cursor != len(targets) or snapshot is not None):
        raise BatchRecoveryRequired("complete signal generation has an unfinished cursor")
    anchors = {row["anchor_field"] for row in plan["relationships"]}
    if cursor and cursor not in {end for _, end in generation_ranges(targets, anchors, progress)}:
        raise BatchRecoveryRequired("signal cursor differs from its frozen anchor packet")
    prefix = set(targets[:cursor])
    expected_skips = [skipped_field(field) for field in targets[:cursor] if field not in anchors]
    if saved.get("field_skips") != expected_skips:
        raise BatchRecoveryRequired("signal skip evidence differs from frozen hypotheses")
    variants, failures = saved.get("variants"), saved.get("field_failures")
    if not isinstance(variants, list) or not isinstance(failures, list):
        raise BatchRecoveryRequired("signal generation evidence is unreadable")
    if any(not isinstance(row, dict) or not isinstance(row.get("field_id"), str)
           for row in variants + failures):
        raise BatchRecoveryRequired("signal generation evidence is unbound")
    generated = {row["field_id"] for row in variants}
    failed = {row["field_id"] for row in failures}
    if generated & failed or (generated | failed) != (prefix & anchors):
        raise BatchRecoveryRequired("signal generation cursor has incomplete hypothesis evidence")
    if progress.get("standalone_policy") != plan.get("standalone_policy"):
        raise BatchRecoveryRequired("standalone policy differs from the frozen structure plan")

def prepare_signal_variants(proposed, field_id, plan, context, catalog, operators, seen):
    """Admit an entire signal family or none of it."""
    hypothesis = next((row for row in plan["relationships"] if row["anchor_field"] == field_id), None)
    if hypothesis is None:
        raise ResearchError("field has no selected signal hypothesis")
    standalone = hypothesis["design"] == "standalone"
    multiple_allowed = (plan.get("standalone_policy") == STANDALONE_POLICY
                        and plan.get("signal_review_contract") == REVIEW_CONTRACT)
    count = len(proposed) if isinstance(proposed, list) else 0
    if (standalone and not 1 <= count <= (MAX_REVIEW_VARIANTS if multiple_allowed else 1)
            or not standalone and count != 3):
        raise ResearchError("signal hypothesis requires its complete planned variant family")
    stages = ("signal",) * count if standalone else ("baseline", "mechanism", "control")
    siblings = standalone and count > 1
    accepted, local_seen, shapes = [], set(seen), set()
    for stage, item in zip(stages, proposed):
        if not isinstance(item, dict) or not has_complete_runner_research(item.get("research")):
            raise ResearchError("signal variant requires complete pre-backtest research")
        item = copy.deepcopy(item)
        if plan.get("signal_review_contract") == REVIEW_CONTRACT:
            # A constructor cannot pre-approve its own output. Recovery
            # independently restores and validates the sealed review.
            item["research"].pop("signal_review", None)
        expression, reason = item.get("expression"), item.get("reason")
        if (not isinstance(expression, str) or not expression.strip() or expression in local_seen
                or not isinstance(reason, str) or not reason.strip()):
            raise ResearchError("signal expression is missing or repeated")
        expected = {field_id} if stage == "baseline" else set(hypothesis["field_ids"])
        evidence = {
            **{key: hypothesis[key] for key in (*RELATIONSHIP_TEXT, *SIGNAL_TEXT, "expected_sign")},
            "contract": SIGNAL_CONTRACT, "hypothesis_id": hypothesis["id"],
            "stage": stage, "component_rationale": reason,
            "expression": expression, "dataset_id": context.dataset_id,
            "field_ids": sorted(expected),
        }
        semantic_evidence = select_semantic_evidence(plan, expected)
        if semantic_evidence is not None:
            evidence["semantic_evidence"] = semantic_evidence
            evidence["field_usage"] = {field: hypothesis["field_usage"][field]
                                       for field in sorted(expected)}
        graph_evidence = select_graph_evidence(plan, [hypothesis], expected)
        if graph_evidence is not None:
            evidence["relationship_graph_evidence"] = graph_evidence
        if "mechanism_key" in hypothesis:
            evidence["mechanism_key"] = hypothesis["mechanism_key"]
            evidence["evaluation_rule"] = hypothesis["evaluation_rule"]
        item["research"]["relationship_evidence"] = evidence
        verdict = validate(expression, context.dataset_id, catalog, operators,
                           operator_definitions=context.operator_catalog,
                           ppa=context.research_type == "PPA", relationship_evidence=evidence)
        if verdict["verdict"] != "PASS" or set(verdict["fields"]) != expected:
            raise ResearchError("signal fields or operators rejected: " + json.dumps(verdict["errors"]))
        shape = (signal_structure_fingerprint(expression, expected, context.operator_catalog)
                 if siblings else structure_fingerprint(expression, expected))
        if shape in shapes:
            raise ResearchError("signal comparison must change structure beyond parameters, signs or equivalent operations")
        shapes.add(shape)
        local_seen.add(expression)
        item["comparison"] = {
            "relationship_id": hypothesis["id"], "stage": stage,
            "parent_expression": accepted[-1]["expression"] if accepted and not standalone else None,
            **({"signal_index": len(accepted) + 1, "signal_count": count} if siblings else {}),
            "added_component": reason, "structure_fingerprint": shape,
        }
        item["field_id"] = field_id
        accepted.append(item)
    return accepted
