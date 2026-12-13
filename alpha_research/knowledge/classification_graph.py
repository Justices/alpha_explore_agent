"""Bounded graph projection over one verified catalog partition.

Only native membership and declared research classifications are shown.
No inferred correlation, lead/lag or economic relationships are invented.
"""
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, RetainedCategoryDirectory, KnowledgeReader,
)
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery


class ClassificationGraph:
    def __init__(self, fields: RetainedFieldDirectory, categories: RetainedCategoryDirectory,
                 knowledge: KnowledgeReader):
        self.fields, self.categories = fields, categories
        self.taxonomies = TaxonomyQuery(knowledge)

    def query(self, *, region, delay, universe, dataset_id=None, category_id=None,
              axis=None, offset=0, limit=25, version=None):
        if (dataset_id is None) == (category_id is None):
            raise ValueError("choose exactly one graph root")
        if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50
                or (axis is not None and (not isinstance(axis, str) or not axis or len(axis) > 120))):
            raise ValueError("invalid graph pagination or axis")
        scope = {"region": region, "delay": delay, "universe": universe}
        if dataset_id is not None:
            evidence = self.fields.field_partition(**scope, dataset_id=dataset_id)
            kind, parent, root_type, member_type = "dataset_taxonomy", dataset_id, "DATASET", "FIELD"
        else:
            evidence = self.categories.category_partition(**scope, category_id=category_id)
            kind, parent, root_type, member_type = "category_taxonomy", category_id, "CATEGORY", "DATASET"
        taxonomy = self.taxonomies.read(evidence, kind)
        classification = taxonomy["research_classification"]
        version_key = fingerprint_json({"identity": evidence["evidence"], "taxonomy": taxonomy.get("taxonomy_sha256"),
                                        "status": taxonomy["taxonomy_status"], "axis": axis, "limit": limit})
        if (offset and version is None) or (version is not None and version != version_key):
            raise ValueError("graph evidence changed; restart from first page")
        identity = evidence["evidence"]
        def node_id(kind, value):
            return fingerprint_json([identity["account_namespace"], identity["origin"], scope,
                                     root_type, parent, kind, value])
        root = node_id(root_type, parent)
        nodes = {root: {"id": root, "type": root_type, "label": parent}}
        edges = []
        rows = sorted(evidence["rows"], key=lambda row: row["id"])
        page = rows[offset:offset + limit]
        if offset > len(rows):
            raise ValueError("invalid graph offset")
        assignments = classification["assignments"] if classification else {}
        # Stable bounded edge limit in addition to the member page limit.
        # Omitting excess classification edges is explicit, never silent.
        omitted = 0
        for row in page:
            member = node_id(member_type, row["id"])
            nodes[member] = {"id": member, "type": member_type, "label": row["id"]}
            edges.append({"source": root, "target": member, "type": "PLATFORM_CONTAINS",
                          "evidence_kind": "PLATFORM", "sha256": evidence["snapshot_sha256"]})
            for tag in assignments.get(row["id"], []):
                if axis is not None and tag["axis"] != axis:
                    continue
                if len(edges) >= 450:
                    omitted += 1
                    continue
                tag_type = "FIELD_FAMILY" if root_type == "DATASET" and tag["axis"] == "field_family" else "TAXON"
                tag_id = node_id(tag_type, [tag["axis"], tag["label"]])
                nodes[tag_id] = {"id": tag_id, "type": tag_type, "label": tag["label"], "axis": tag["axis"]}
                edges.append({"source": member, "target": tag_id, "type": "CLASSIFIED_AS",
                              "evidence_kind": "SEMANTIC_INFERRED", "sha256": taxonomy["taxonomy_sha256"],
                              "rule_ids": tag["rule_ids"]})
        next_offset = offset + len(page)
        return {"scope": scope, "root": root, "version": version_key,
                "catalog_sha256": evidence["snapshot_sha256"], "taxonomy_status": taxonomy["taxonomy_status"],
                "taxonomy_sha256": taxonomy.get("taxonomy_sha256"),
                "nodes": list(nodes.values()), "edges": edges, "member_count": len(rows),
                "offset": offset, "next_offset": next_offset if next_offset < len(rows) else None,
                "omitted_classification_edges": omitted,
                "complete": next_offset == len(rows) and offset == 0 and omitted == 0}
