"""Read a Dataset's independent semantic proposal against its exact source."""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.semantic_inputs import dataset_input
from alpha_research.knowledge.profile_query import current_object


class DatasetSemanticQuery:
    def __init__(self, knowledge):
        self.knowledge = knowledge

    def read(self, partition):
        result = {"status": "NOT_FOUND", "sha256": None, "claims": [], "reason": None,
                  "observations_status": "UNKNOWN"}
        try:
            dataset = partition["dataset"]
            if dataset["id"] != partition["evidence"]["dataset_id"]:
                raise ValueError("Dataset identity mismatch")
            source = partition["dataset_evidence"]
            if (source["kind"] != "dataset_scope_catalog"
                    or source["scope"] != partition["evidence"]["scope"]
                    or source["account_namespace"] != partition["evidence"]["account_namespace"]
                    or source["origin"] != partition["evidence"]["origin"]):
                raise ValueError("Dataset source identity mismatch")
            if source.get("dataset_id") is None:
                key = KnowledgeKey.from_evidence(source, "dataset_semantics", dataset["id"])
                saved = self.knowledge.latest(key)
                if saved["status"] == "AVAILABLE":
                    return current_object(saved, key, source, {dataset["id"]: dataset})
            elif source["dataset_id"] != dataset["id"] or source.get("retained") is not True:
                raise ValueError("legacy Dataset source mismatch")
            key = KnowledgeKey.from_evidence(partition["evidence"], "dataset_semantics", "default")
            saved = self.knowledge.latest(key)
            if saved["status"] == "AVAILABLE":
                result["sha256"] = saved["sha256"]
                body = saved["record"]["body"]
                sampled = [row for row in sorted(partition["rows"], key=lambda item: item["id"])
                           if row["id"] in body["sample_member_ids"]]
                if (saved["record"]["evidence"]["sha256"] != partition["snapshot_sha256"] or
                        body["dataset_id"] != dataset["id"] or
                        body["source_definition_sha256"] != fingerprint_json(dataset) or
                        body["dataset_catalog_sha256"] != source["sha256"] or
                        body["field_catalog_sha256"] != partition["snapshot_sha256"] or
                        [row["id"] for row in sampled] != body["sample_member_ids"] or
                        body["semantic_input_sha256"] != dataset_input(dataset, sampled)):
                    result["status"] = "STALE"
                elif body["status"] in {"PROPOSED", "UNKNOWN"}:
                    result.update(status=body["status"], claims=body["claims"],
                                  reason=body.get("reason"),
                                  observations_status=body["observations_status"],
                                  sample_count=body["sample_count"],
                                  total_count=body["total_count"],
                                  sample_complete=body["sample_complete"])
                else:
                    raise ValueError("invalid Dataset semantic status")
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "sha256": None, "claims": [], "reason": None,
                    "observations_status": "UNKNOWN"}
        return result
