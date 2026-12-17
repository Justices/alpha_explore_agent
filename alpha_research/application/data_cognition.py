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
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
from alpha_research.state.fingerprint import fingerprint_json


class DataCognition:
    def __init__(self, fields: RetainedFieldDirectory, categories: RetainedCategoryDirectory,
                 discovery: TaxonomyDiscovery, publisher: EvidencePublisher, *, field_discovery=None,
                 knowledge=None):
        self.fields, self.categories = fields, categories
        self.discovery, self.publisher = discovery, publisher
        self.field_discovery, self.knowledge = field_discovery, knowledge

    def discover_and_publish(self, *, region, delay, universe, dataset_id=None,
                             category_id=None, maximum=100, expected=None, include_field_semantics=False,
                             field_limit=79):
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
        if type(field_limit) is not int or not 0 <= field_limit <= 100:
            raise ValueError("invalid field semantic model budget")
        prior = (TaxonomyQuery(self.knowledge).read(partition, kind)
                 if include_field_semantics and expected is not None else None)
        if (prior is not None and prior["taxonomy_status"] == "PROPOSED"
                and prior.get("taxonomy_sha256") == expected):
            taxonomy_result = {"status": "UNCHANGED", "sha256": expected,
                               "classification": prior["research_classification"]}
        else:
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
        rows = sorted(partition["rows"], key=lambda row: row["id"])
        known = FieldSemanticQuery(self.knowledge).read(partition, [
            {"id": row["id"], "definition_sha256": fingerprint_json(row)} for row in rows])
        # A damaged or unreadable record is not a cache miss: recovery must
        # resolve it before another model decision can replace its provenance.
        if any(row["semantic_status"] == "UNAVAILABLE" for row in known):
            raise ValueError("field semantic evidence is unavailable")
        terminal = {"PROPOSED", "UNKNOWN"}
        missing_text = [(row, status) for row, status in zip(rows, known)
                        if status["semantic_status"] not in terminal and
                        not any(isinstance(row.get(name), str) and row[name].strip()
                                for name in ("description", "name"))]
        pending = [(row, status) for row, status in zip(rows, known)
                   if status["semantic_status"] not in terminal and
                   any(isinstance(row.get(name), str) and row[name].strip()
                       for name in ("description", "name"))]
        receipts = []
        for row, status in missing_text:
            field_key = KnowledgeKey.from_evidence(evidence, "field_semantics", row["id"])
            body = {"field_id": row["id"], "status": "UNKNOWN",
                    "reason": "DESCRIPTION_UNAVAILABLE", "source_definition_sha256": fingerprint_json(row),
                    "claims": [], "observations_status": "UNKNOWN"}
            receipt = self.publisher.publish(field_key, proposal(field_key, evidence, body,
                                             "local-field-semantics"), expected=status["semantic_sha256"])
            receipts.append({"field_id": row["id"], **receipt})
        selected = pending[:min(maximum, field_limit)]
        model_unknown = 0
        for row, status in selected:
            discovered = self.field_discovery.discover({**partition, "rows": [row]}, maximum=1)
            if len(discovered["items"]) != 1 or discovered["items"][0]["field_id"] != row["id"]:
                raise ValueError("field semantic decision differs from frozen member")
            item = discovered["items"][0]
            model_unknown += item["status"] == "UNKNOWN"
            field_key = KnowledgeKey.from_evidence(evidence, "field_semantics", row["id"])
            receipt = self.publisher.publish(field_key, proposal(field_key, evidence, item,
                                             "model-field-semantics"), expected=status["semantic_sha256"])
            receipts.append({"field_id": row["id"], **receipt})
        remaining = len(pending) - len(selected)
        unknown = sum(row["semantic_status"] == "UNKNOWN" for row in known) + len(missing_text) + model_unknown
        conflicts = sum(row["status"] == "CONFLICT" for row in receipts)
        return {**taxonomy_result, "status": ("PARTIAL" if taxonomy_result["status"] == "CONFLICT"
                or remaining or unknown or conflicts
                else taxonomy_result["status"]),
                "field_semantics": {"items": receipts[:100],
                                    "sample_count": len(selected) + len(missing_text),
                                    "total_count": len(rows),
                                    "previously_available": sum(row["semantic_status"] == "PROPOSED" for row in known),
                                    "remaining_count": remaining, "unknown_count": unknown,
                                    "receipts_truncated": len(receipts) > 100,
                                    "conflict_count": conflicts,
                                    "sample_complete": remaining == 0 and unknown == 0 and conflicts == 0}}
