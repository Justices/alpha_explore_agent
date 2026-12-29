"""Review and revise one retained classification with an explicit CAS and impact digest."""
from collections import Counter

from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.knowledge.intelligence_contracts import digest_value, predecessor_digest, text_value
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.taxonomy_publication import classification_proposal
from alpha_research.state.fingerprint import fingerprint_json


def revision(reader, key, read_archive, request, *, publisher=None):
    expected = predecessor_digest(request["expected"])
    reason = text_value(request["reason"], 1000)
    selected = reader.version(key, expected)
    if isinstance(request["expected"], dict) and (selected.get("publication_no") != request["expected"]["publication_no"]
            or selected.get("write_basis") is not True):
        raise CatalogVersionChanged("原审批所依据的发布序号已变化")
    if selected["status"] != "AVAILABLE":
        raise CatalogVersionChanged("待修订的分类版本不可读")
    original = selected["record"]
    source = original["evidence"]
    rows = read_archive(source)
    spec = request["specification"]
    if not isinstance(spec, dict) or set(spec) - {"rules", "exclusive_axes", "vocabulary"}:
        raise ValueError("分类规范格式无效")
    previous = Taxonomy(**original["body"]["specification"])
    taxonomy = Taxonomy(**spec).upgraded(previous.vocabulary or ())
    if key.kind != "dataset_taxonomy" and any(r["axis"] == "field_family" for r in taxonomy.rules):
        raise ValueError("Dataset 分类不接受字段族")
    old = previous.classify(rows)["assignments"]
    current = taxonomy.classify(rows)
    assigned = current["assignments"]
    support = {rid for tags in assigned.values() for tag in tags for rid in tag["rule_ids"]}
    unsupported = sorted(r["id"] for r in taxonomy.rules if r["id"] not in support)
    changed = sorted(i for i in assigned if old[i] != assigned[i])
    reviews = request["reviews"]
    if not isinstance(reviews, list) or len(reviews) > 100:
        raise ValueError("每次最多记录 100 条抽查")
    reviewed, counts = set(), Counter()
    for entry in reviews:
        if (not isinstance(entry, dict) or set(entry) != {"id", "outcome", "basis"}
                or not isinstance(entry["id"], str) or entry["id"] not in old or entry["id"] in reviewed
                or entry["outcome"] not in ("CORRECT", "INCORRECT", "UNKNOWN")):
            raise ValueError("抽查对象或结论无效")
        text_value(entry["basis"], 1000)
        reviewed.add(entry["id"])
        counts[entry["outcome"]] += 1
    evaluated = counts["CORRECT"] + counts["INCORRECT"]
    review = {"previous_sha256": expected, "reason": reason, "reviews": reviews,
              "review_counts": {k: counts[k] for k in ("CORRECT", "INCORRECT", "UNKNOWN")},
              "reviewed_accuracy": counts["CORRECT"] / evaluated if evaluated else None,
              "changed": len(changed), "examples": changed[:25], "unsupported_rule_ids": unsupported,
              "old_rule_version": previous.version, "new_rule_version": taxonomy.version}
    record = classification_proposal(key, source, taxonomy, rows, "manual-review", discovery={"review": review})
    profiles = record["body"]["classified_profiles"]
    before = original["body"].get("classified_profiles", {}).get("field_members", [])
    old_members = {r["field_id"]: r["family_ids"] for r in before}
    mapping = {}
    for member in profiles.get("field_members", []):
        for family_id in old_members.get(member["field_id"], []):
            mapping.setdefault(family_id, set()).update(member["family_ids"])
    review["family_overlap"] = {k: sorted(v) for k, v in mapping.items()}
    digest = fingerprint_json(record)
    if publisher is None:
        return {"status": "PREVIEW", "impact_sha256": digest, "coverage": profiles["coverage"],
                "quality": profiles["quality"], **review}
    if digest_value(request["impact_sha256"]) != digest:
        raise CatalogVersionChanged("修订内容与预览不一致")
    if unsupported:
        raise ValueError("请移除没有成员支持的规则后重新预览")
    return publisher.publish(key, record, expected=request["expected"])
