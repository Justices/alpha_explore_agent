"""V2 vocabulary and evidence-based family sampling. No cross-partition aliasing."""
from collections import defaultdict

from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.state.fingerprint import fingerprint_json


def vocabulary_for(rules, exclusive_axes, previous=()):
    known = {(r["axis_id"], r["display"]): r for r in previous}
    labels = sorted({(row["axis"], row["label"]) for row in rules})
    return [{**known.get((axis, label), {
        "axis_id": axis, "display": label, "definition": label, "aliases": [], "parent_id": None,
        "label_id": fingerprint_json([axis, label])}), "exclusive": axis in exclusive_axes}
        for axis, label in labels]


def validate_vocabulary(value, rules, exclusive_axes):
    if not isinstance(value, list) or len(value) > 256:
        raise ValueError("invalid taxonomy vocabulary")
    labels, ids = set(), {}
    for row in value:
        if not isinstance(row, dict) or set(row) != {
                "axis_id", "label_id", "display", "definition", "aliases", "exclusive", "parent_id"}:
            raise ValueError("invalid taxonomy vocabulary entry")
        for k in ("axis_id", "label_id", "display", "definition"):
            text_value(row[k], 1200 if k == "definition" else 512)
        axis = row["axis_id"]
        pair = (axis, row["display"])
        aliases = row["aliases"]
        if (pair in labels or row["label_id"] in ids or row["exclusive"] is not (axis in exclusive_axes)
                or not isinstance(aliases, list) or len(aliases) > 32
                or len({text_value(a) for a in aliases}) != len(aliases)):
            raise ValueError("ambiguous vocabulary or axis")
        if row["parent_id"] is not None:
            text_value(row["parent_id"])
        labels.add(pair)
        ids[row["label_id"]] = row
    if labels != {(row["axis"], row["label"]) for row in rules}:
        raise ValueError("vocabulary and taxonomy rules disagree")
    for row in value:
        visited, parent = {row["label_id"]}, row["parent_id"]
        while parent is not None:
            if parent in visited or parent not in ids or ids[parent]["axis_id"] != row["axis_id"]:
                raise ValueError("invalid vocabulary hierarchy")
            visited.add(parent)
            parent = ids[parent]["parent_id"]
    return sorted(value, key=lambda item: (item["axis_id"], item["label_id"]))


def family_details(group, rows, taxonomy, classification, previous):
    label = group["label"]
    term = next(x for x in taxonomy.vocabulary if x["axis_id"] == "field_family" and x["display"] == label)
    members = set(group["member_ids"])
    variants, controls = defaultdict(list), []
    for field_id in sorted(rows):
        row = rows[field_id]
        if field_id not in members:
            if len(controls) < 3:
                controls.append(field_id)
            continue
        tags = sorted((t["axis"], t["label"]) for t in classification["assignments"][field_id]
                      if t["axis"] != "field_family")
        signature = fingerprint_json([row.get(k) for k in ("type", "units", "horizon", "period")] + [tags])
        variants[signature].append(field_id)
    strata = sorted(variants.values(), key=lambda ids: ids[0])
    representatives = [ids[i] for i in range(min(12, len(members))) for ids in strata if len(ids) > i][:12]
    rules = [r["id"] for r in taxonomy.rules if r["axis"] == "field_family" and r["label"] == label]
    return {"label_id": term["label_id"], "definition": term["definition"],
            "legacy_family_id": previous, "inclusion_rule_ids": rules,
            "exclusion": "NO_MATCHING_INCLUSION_RULE", "member_ids": sorted(members),
            "selection": "ROUND_ROBIN_BY_CLASSIFICATION_TYPE_UNIT_HORIZON_THEN_ID",
            "representative_ids": representatives, "counterexample_ids": controls,
            "variant_count": len(strata), "unsampled_variants": max(0, len(strata) - len(representatives)),
            "variant_examples": [{"representative_id": ids[0], "count": len(ids)} for ids in strata[:12]]}


def quality_review(classification, rows):
    support, strata = defaultdict(set), defaultdict(list)
    conflicts = {x["id"] for x in classification["conflicts"]}
    for row in sorted(rows, key=lambda r: r["id"]):
        member = row["id"]
        tags = classification["assignments"][member]
        families = [t["label"] for t in tags if t["axis"] == "field_family"]
        status = "CONFLICT" if member in conflicts else "CLASSIFIED" if tags else "UNCLASSIFIED"
        strata[(status, str(row.get("type") or ""), tuple(sorted(families)))].append(member)
        for tag in tags:
            for rule in tag["rule_ids"]:
                support[rule].add(member)
    return {"accuracy": None, "sample_ids": [ids[0] for _, ids in sorted(strata.items())][:100],
            "rule_support": [{"rule_id": rule, "matched": len(ids), "examples": sorted(ids)[:3]}
                             for rule, ids in sorted(support.items())], "scanned": len(rows)}
