"""Join one exact field partition to optional knowledge, reading semantic keys only for the page."""
from alpha_research.application.queries.pagination import matches_query, page_rows, validate_page, validate_search
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
from alpha_research.knowledge.intelligence_contracts import digest_value, KnowledgeReader
from alpha_research.knowledge.profile_diagnostics import diagnostic_counts
from alpha_research.knowledge.profile_query import family_semantics
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.state.fingerprint import fingerprint_json


class ProfileMembers:
    def __init__(self, partition, reader: KnowledgeReader):
        self.partition, self.reader = partition, reader
        self.taxonomy = TaxonomyQuery(reader).read(partition, "dataset_taxonomy")
        profiles = self.taxonomy.get("classified_profiles", {})
        self.members = {row["field_id"]: row for row in profiles.get("field_members", [])}
        self.families = {row["family_id"]: row for row in profiles.get("field_families", [])}
        self.index = {r["id"]: r for r in partition["rows"]}

    def page(self, items):
        enriched = []
        for item in items:
            member = self.members.get(item["id"], {})
            refs = [{"family_id": fid, "version": self.families[fid]["version"],
                     "label": self.families[fid]["label"], "taxonomy_sha256": self.taxonomy["taxonomy_sha256"]}
                    for fid in member.get("family_ids", [])]
            enriched.append({**item, "definition_sha256": fingerprint_json(self.index[item["id"]]),
                             "classification_tags": member.get("classification", []), "family_refs": refs,
                             "classification_status": member.get("classification_status", "UNKNOWN"),
                             "conflicting_axes": member.get("conflicting_axes", []),
                             "taxonomy_sha256": self.taxonomy.get("taxonomy_sha256"),
                             "observed_at": self.partition["evidence"]["observed_at"]})
        return FieldSemanticQuery(self.reader).read(self.partition, enriched)

    def family(self, family_id, taxonomy_sha256, *, q, page, page_size, read_profile):
        validate_page(page, page_size)
        needle = validate_search(q, "asc")
        if (not taxonomy_sha256 or digest_value(taxonomy_sha256) != self.taxonomy.get("taxonomy_sha256")
                or self.taxonomy["taxonomy_status"] != "PROPOSED"):
            raise CatalogVersionChanged("分类证据已变化，请重新读取字段族")
        family = self.families.get(digest_value(family_id))
        if family is None:
            raise CatalogVersionChanged("该版本下没有此字段族")
        ids = sorted(i for i, row in self.members.items() if family_id in row["family_ids"])
        if len(ids) != family["member_count"] or len(ids) != len(set(ids)):
            raise CatalogVersionChanged("字段族成员不完整")
        matches = [i for i in ids if matches_query(self.index[i], needle, ("id", "name", "description"))]
        selected = page_rows(matches, page=page, page_size=page_size)
        diagnostics = {i: read_profile(self.index[i]) for i in ids}
        rows = [{"id": i, **{k: self.index[i].get(k) for k in ("type", "units", "name", "description")},
                 "profile_sha256": diagnostics[i]["sha256"] if diagnostics[i] else None}
                for i in selected["items"]]
        selected["items"] = self.page(rows)
        source = self.partition["evidence"]
        return {**selected, "scope": source["scope"], "source": source, "dataset_id": source["dataset_id"],
                "catalog_sha256": source["sha256"], "taxonomy_sha256": taxonomy_sha256,
                "family_version": family["version"], "family_id": family_id, "complete": True,
                "family": {k: v for k, v in family.items() if k != "member_ids"},
                "semantics": family_semantics(self.reader, source, self.index, family, taxonomy_sha256),
                "diagnostics": diagnostic_counts(diagnostics)}
