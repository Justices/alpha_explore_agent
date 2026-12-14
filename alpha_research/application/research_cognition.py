"""Independent research cognition discovery and explicit proposal publication."""
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, EvidencePublisher, KnowledgeKey, digest_value,
)
from alpha_research.knowledge.direction_discovery import ResearchDirectionDiscovery
from alpha_research.research_intelligence import publish_direction


class ResearchCognition:
    def __init__(self, fields: RetainedFieldDirectory, discovery: ResearchDirectionDiscovery,
                 publisher: EvidencePublisher):
        self.fields, self.discovery, self.publisher = fields, discovery, publisher

    def discover_and_publish(self, *, region, delay, universe, dataset_id, maximum=100, expected=None):
        expected = {} if expected is None else expected
        if not isinstance(expected, dict):
            raise ValueError("direction version expectations must be a mapping")
        for version in expected.values():
            if version is not None:
                digest_value(version)
        scope = {"region": region, "delay": delay, "universe": universe}
        partition = self.fields.field_partition(**scope, dataset_id=dataset_id, retain=True)
        evidence = partition["evidence"]
        target = KnowledgeKey.from_evidence(evidence, "research_direction", "_")
        if (target.scope != scope or target.dataset_id != dataset_id or evidence.get("retained") is not True
                or evidence["sha256"] != partition["snapshot_sha256"]):
            raise ValueError("research cognition evidence mismatch")
        proposed = self.discovery.discover(partition, maximum=maximum)
        metadata = {name: proposed[name] for name in ("lineage", "limitations", "sample_count",
                                                        "total_count", "sample_complete", "catalog_sha256")}
        if "knowledge_hints" in proposed:
            metadata["knowledge_hints"] = proposed["knowledge_hints"]
        receipts = []
        for item in proposed["directions"]:
            key = KnowledgeKey.from_evidence(evidence, "research_direction", item["id"])
            direction = {name: value for name, value in item.items()
                         if name not in {"id", "execution_status", "validation_status"}}
            receipt = publish_direction(self.publisher, key, evidence, partition["rows"], direction,
                                        "model-discovery", expected.get(item["id"]), discovery=metadata)
            receipts.append({"direction_id": item["id"], **receipt})
        status = ("NO_PROPOSALS" if not receipts else
                  "PARTIAL" if any(row["status"] == "CONFLICT" for row in receipts) else "PROPOSED")
        return {"status": status,
                "receipts": receipts, "discovery": metadata}
