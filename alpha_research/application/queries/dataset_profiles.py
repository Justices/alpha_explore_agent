"""Read scope and Category classifications independently on the same native Dataset rows."""
from collections import defaultdict

from alpha_research.domain.catalog import dataset_category
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.profile_query import current_object, ERRORS
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery


def dataset_profile(reader, source, rows, dataset_id=None):
    def classification(evidence, members, kind):
        return TaxonomyQuery(reader).read(
            {"rows": members, "scope": evidence["scope"], "evidence": evidence,
             "snapshot_sha256": evidence["sha256"]}, kind)

    scope = classification(source, rows, "scope_dataset_taxonomy")
    profiles = scope.get("classified_profiles", {})
    result = {"source": source, "scope": source["scope"], "catalog_sha256": source["sha256"],
              "total": len(rows), "uncategorized": sum(not dataset_category(r.get("category")) for r in rows),
              "taxonomy_status": scope["taxonomy_status"], "taxonomy_sha256": scope.get("taxonomy_sha256"),
              "coverage": profiles.get("coverage"), "sample_count": scope.get("sample_count"),
              "quality": profiles.get("quality"), "vocabulary": profiles.get("vocabulary"),
              "profile": profiles.get("scope_dataset_profile")}
    if dataset_id is None:
        return result
    index = {r["id"]: r for r in rows}
    if dataset_id not in index:
        raise ValueError("Dataset 不属于当前范围")
    dataset = index[dataset_id]
    category = dataset_category(dataset.get("category"))
    sources = {"scope_dataset_taxonomy": scope}
    if category:
        members = [r for r in rows if dataset_category(r.get("category")) == category]
        sources["category_taxonomy"] = classification(
            {**source, "kind": "dataset_catalog", "category_id": category}, members, "category_taxonomy")
    axes = defaultdict(dict)
    tags = {}
    for kind, view in sources.items():
        classification_result = view.get("research_classification") or {}
        labels = classification_result.get("assignments", {}).get(dataset_id, [])
        tags[kind] = {"sha256": view.get("taxonomy_sha256"), "status": view["taxonomy_status"],
                      "tags": labels, "conflicts": [c for c in classification_result.get("conflicts", [])
                                                  if c["id"] == dataset_id]}
        for tag in labels:
            axes[tag["axis"]].setdefault(kind, set()).add(tag["label"])
    differences = sorted(k for k, by_source in axes.items()
                         if len({tuple(sorted(x)) for x in by_source.values()}) > 1)
    try:
        key = KnowledgeKey.from_evidence(source, "dataset_semantics", dataset_id)
        saved = reader.latest(key)
        semantic = (current_object(saved, key, source, index) if saved["status"] == "AVAILABLE"
                    else {"status": saved["status"], "claims": []})
    except ERRORS:
        semantic = {"status": "UNAVAILABLE", "claims": []}
    return {**result, "dataset": dataset, "classifications": tags, "disagreeing_axes": differences,
            "individual_dataset_semantics": semantic}
