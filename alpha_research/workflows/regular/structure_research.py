import copy
from alpha_research.workflows.regular.contracts import has_complete_runner_research
import json
from alpha_research.workflows.regular.signal_research import prepare_signal_variants
from alpha_research.expressions.structure import structure_fingerprint
from alpha_research.expressions.validator import validate
from alpha_research.expressions.relationships import RELATIONSHIP_TEXT, SIGNAL_TEXT

from alpha_research.domain.signal_variants import STANDALONE_POLICY

from alpha_research.qualification.ppa import PPA_MAX_FIELDS

from alpha_research.workflows.regular.errors import ResearchError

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
