"""Orchestrate one explicit taxonomy discovery and publication.

The caller owns model authorization, task identity and lifecycle. The same
retained partition is supplied to discovery and publication.
"""
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, RetainedCategoryDirectory, EvidencePublisher, KnowledgeKey, proposal,
)
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.taxonomy_publication import publish_classification
from alpha_research.knowledge.taxonomy_discovery import TaxonomyDiscovery


class DataCognition:
    def __init__(self, fields: RetainedFieldDirectory, categories: RetainedCategoryDirectory,
                 discovery: TaxonomyDiscovery, publisher: EvidencePublisher, *, field_discovery=None,
                 knowledge=None):
        self.fields, self.categories = fields, categories
        self.discovery, self.publisher = discovery, publisher
        self.field_discovery, self.knowledge = field_discovery, knowledge

    def discover_and_publish(self, *, region, delay, universe, dataset_id=None,
                             category_id=None, maximum=100, expected=None, include_field_semantics=False):
        if (dataset_id is None) == (category_id is None):
            raise ValueError("choose exactly one data cognition target")
        scope = {"region": region, "delay": delay, "universe": universe}
        if dataset_id is not None:
            partition = self.fields.field_partition(**scope, dataset_id=dataset_id, retain=True)
            kind = "dataset_taxonomy"
        else:
            partition = self.categories.category_partition(**scope, category_id=category_id, retain=True)
            kind = "category_taxonomy"
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, kind, "default")
        if (key.scope != scope or key.dataset_id != dataset_id or key.category_id != category_id
                or evidence.get("retained") is not True or evidence["sha256"] != partition["snapshot_sha256"]):
            raise ValueError("data cognition evidence mismatch")
        if include_field_semantics and (dataset_id is None or self.field_discovery is None or self.knowledge is None
                                        or partition.get("cognition_schema_version") != 3):
            raise ValueError("field semantic discovery is unavailable for this cognition task")
        proposed = self.discovery.discover(partition, maximum=maximum)
        taxonomy = Taxonomy(**proposed["specification"])
        metadata = {name: proposed[name] for name in ("lineage", "rationale", "limitations", "sample_count",
                                                        "total_count", "sample_complete", "catalog_sha256")}
        for name in ("semantic_profile", "knowledge_hints"):
            if name in proposed:
                metadata[name] = proposed[name]
        taxonomy_result = publish_classification(self.publisher, key, evidence, taxonomy, partition["rows"],
                                                 "model-discovery", expected, discovery=metadata)
        if not include_field_semantics:
            return taxonomy_result
        discovered = self.field_discovery.discover(partition, maximum=maximum)
        receipts = []
        for item in discovered["items"]:
            if item["status"] == "UNKNOWN":
                receipts.append({"field_id": item["field_id"], "status": "UNKNOWN",
                                 "reason": item.get("reason", "INSUFFICIENT_DESCRIPTION")})
                continue
            field_key = KnowledgeKey.from_evidence(evidence, "field_semantics", item["field_id"])
            previous = self.knowledge.latest(field_key)["sha256"]
            record = proposal(field_key, evidence, item, "model-field-semantics")
            receipt = self.publisher.publish(field_key, record, expected=previous)
            receipts.append({"field_id": item["field_id"], **receipt})
        return {**taxonomy_result, "status": ("PARTIAL" if taxonomy_result["status"] == "CONFLICT"
                or any(row["status"] == "CONFLICT" for row in receipts) else taxonomy_result["status"]),
                "field_semantics": {"items": receipts, "sample_count": discovered["sample_count"],
                                    "total_count": discovered["total_count"],
                                    "sample_complete": discovered["sample_complete"]}}
