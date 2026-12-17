"""Optional taxonomy query: only current exact evidence can enrich a view."""
from alpha_research.knowledge.intelligence_contracts import KnowledgeReader, KnowledgeKey
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.classified_profiles import classified_profiles


class TaxonomyQuery:
    def __init__(self, knowledge: KnowledgeReader):
        self.knowledge = knowledge

    def read(self, partition, kind):
        result = {"taxonomy_status": "NOT_FOUND", "research_classification": None}
        try:
            key = KnowledgeKey.from_evidence(partition["evidence"], kind, "default")
            saved = self.knowledge.latest(key)
            result["taxonomy_status"] = saved["status"]
            if saved["status"] == "AVAILABLE":
                result["taxonomy_sha256"] = saved["sha256"]
                record = saved["record"]
                if record["evidence"]["sha256"] == partition["snapshot_sha256"]:
                    body = record["body"]
                    taxonomy = Taxonomy(**body["specification"])
                    inputs = body.get("member_inputs")
                    if inputs is not None:
                        if inputs != taxonomy.member_inputs(partition["rows"]) or body["classification"]["rule_version"] != taxonomy.version:
                            raise ValueError("stored classification inputs mismatch")
                        result["research_classification"] = body["classification"]
                    else:
                        result["research_classification"] = taxonomy.classify(partition["rows"])
                    discovery = body.get("discovery", {})
                    profiles = classified_profiles(key, partition["evidence"], taxonomy,
                                                   result["research_classification"], partition["rows"],
                                                   discovery=discovery)
                    if "classified_profiles" in body:
                        stored = body["classified_profiles"]
                        # Earlier v1 projections did not materialize field members.
                        # Every retained key must still match the canonical source.
                        if (not isinstance(stored, dict) or
                                any(key not in profiles or profiles[key] != value
                                    for key, value in stored.items()) or
                                any(key not in stored for key in profiles if key != "field_members")):
                            raise ValueError("stored classified profile differs from canonical taxonomy")
                    result["classified_profiles"] = profiles
                    result["taxonomy_status"] = "PROPOSED"
                    if "semantic_profile" in discovery:
                        if discovery.get("catalog_sha256") == partition["snapshot_sha256"]:
                            result["semantic_profile"] = discovery["semantic_profile"]
                            result["semantic_status"] = "PROPOSED"
                        else:
                            result["semantic_status"] = "STALE"
                else:
                    result["taxonomy_status"] = "STALE"
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            result = {"taxonomy_status": "UNAVAILABLE", "research_classification": None}
        return result
