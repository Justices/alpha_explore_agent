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
