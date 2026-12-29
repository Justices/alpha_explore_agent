"""Optional taxonomy query: only current exact evidence can enrich a view."""
from alpha_research.knowledge.intelligence_contracts import KnowledgeReader, KnowledgeKey
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.classified_profiles import classified_profiles


class TaxonomyQuery:
    def __init__(self, knowledge: KnowledgeReader):
        self.knowledge = knowledge

    def read(self, partition, kind):
        try:
            key = KnowledgeKey.from_evidence(partition["evidence"], kind, "default")
            saved = self.knowledge.latest(key)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return {"taxonomy_status": "UNAVAILABLE", "research_classification": None}
        return self.project(partition, kind, saved)

    @staticmethod
    def project(partition, kind, saved):
        """Validate a single already-selected version without rereading latest."""
        result = {"taxonomy_status": "NOT_FOUND", "research_classification": None}
        try:
            key = KnowledgeKey.from_evidence(partition["evidence"], kind, "default")
            result["taxonomy_status"] = saved["status"]
            if saved["status"] == "AVAILABLE":
                result["taxonomy_sha256"] = saved["sha256"]
                if "publication_no" in saved:
                    result["taxonomy_publication_no"] = saved["publication_no"]
                record = saved["record"]
                if (kind == "scope_dataset_taxonomy" or "key" in record) and record["key"] != key.payload():
                    raise ValueError("scope taxonomy version identity mismatch")
                if record["evidence"]["sha256"] == partition["snapshot_sha256"]:
                    body = record["body"]
                    taxonomy = Taxonomy(**body["specification"])
                    if taxonomy.vocabulary is not None and record["evidence"] != {**partition["evidence"], "retained": True}:
                        raise ValueError("v2 taxonomy source mismatch")
                    inputs = body.get("member_inputs")
                    if inputs is not None:
                        if inputs != taxonomy.member_inputs(partition["rows"]) or body["classification"]["rule_version"] != taxonomy.version:
                            raise ValueError("stored classification inputs mismatch")
                        result["research_classification"] = body["classification"]
                    else:
                        result["research_classification"] = taxonomy.classify(partition["rows"])
                    discovery = body.get("discovery", {})
                    if kind == "scope_dataset_taxonomy":
                        if ("classified_profiles" not in body or inputs is None
                                or not isinstance(discovery, dict)
                                or record["evidence"]["observed_at"] != partition["evidence"]["observed_at"]):
                            raise ValueError("incomplete scope classification evidence")
                        count = discovery.get("sample_count")
                        total = len(partition["rows"])
                        if (discovery.get("catalog_sha256") == partition["snapshot_sha256"]
                                and type(count) is int and 0 <= count <= min(total, 100)
                                and type(discovery.get("total_count")) is int and discovery["total_count"] == total
                                and discovery.get("sample_complete") is (count == total)):
                            result["sample_count"] = count
                    profiles = classified_profiles(key, partition["evidence"], taxonomy,
                                                   result["research_classification"], partition["rows"],
                                                   discovery=discovery)
                    if taxonomy.vocabulary is not None and (
                            body.get("classified_profiles") != profiles or inputs is None
                            or taxonomy.classify(partition["rows"]) != result["research_classification"]):
                        raise ValueError("incomplete v2 taxonomy projection")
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
