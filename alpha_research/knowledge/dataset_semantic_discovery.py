"""Independent Dataset economic semantics from one retained platform partition."""
from alpha_research.knowledge.cognition_discovery import discovery_result, evidence_limitations, sample_context
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.state.fingerprint import fingerprint_json, canonical_json_bytes
from alpha_research.knowledge.semantic_inputs import dataset_input, dataset_definition


DATASET_AXES = frozenset({
    "economic_domain", "economic_object", "data_source", "generation_mechanism",
    "information_type", "temporal_characteristics", "indicator_system",
    "research_boundary", "quality_risks", "research_opportunities",
})


class DatasetSemanticDiscovery:
    def __init__(self, decisions):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        if (partition.get("cognition_schema_version") != 3 or
                partition["evidence"]["kind"] != "field_catalog"):
            raise ValueError("Dataset semantics require frozen v3 field catalog")
        native = partition["dataset"]
        if not isinstance(native, dict) or native.get("id") != partition["evidence"]["dataset_id"]:
            raise ValueError("Dataset definition differs from frozen target")
        source = partition.get("dataset_evidence")
        if (not isinstance(source, dict) or source.get("kind") != "dataset_scope_catalog"
                or source.get("retained") is not True
                or source.get("scope") != partition["evidence"]["scope"]
                or source.get("account_namespace") != partition["evidence"]["account_namespace"]
                or source.get("origin") != partition["evidence"]["origin"]):
            raise ValueError("Dataset definition lacks retained scope evidence")
        sample = sample_context(partition, maximum=maximum)
        if not isinstance(native.get("description"), str) or not native["description"].strip():
            return {"dataset_id": native["id"], "status": "UNKNOWN",
                    "reason": "DESCRIPTION_UNAVAILABLE",
                    "source_definition_sha256": fingerprint_json(native),
                    "dataset_catalog_sha256": source["sha256"],
                    "semantic_input_sha256": dataset_input(native, sample["members"]),
                    "sample_member_ids": [row["id"] for row in sample["members"]],
                    "field_catalog_sha256": sample["catalog_sha256"],
                    "sample_count": sample["sample_count"],
                    "total_count": sample["total_count"],
                    "sample_complete": sample["sample_complete"],
                    "claims": [], "limitations": [], "observations_status": "UNKNOWN"}
        context = {"scope": sample["scope"], "dataset": dataset_definition(native),
                   "catalog_sha256": sample["catalog_sha256"],
                   "members": sample["members"], "sample_count": sample["sample_count"],
                   "total_count": sample["total_count"], "sample_complete": sample["sample_complete"]}
        if len(canonical_json_bytes(context)) > 60000:
            raise ValueError("Dataset semantic context exceeds model evidence budget")
        decision, lineage = discovery_result(self.decisions, "discover_dataset_semantics_v1", context)
        if set(decision) != {"claims", "limitations"} or not isinstance(decision["claims"], list):
            raise ValueError("invalid Dataset semantic decision")
        if len(decision["claims"]) > len(DATASET_AXES):
            raise ValueError("Dataset semantic claim limit exceeded")
        evidence_limitations(decision["limitations"])
        seen, claims = set(), []
        for claim in decision["claims"]:
            if not isinstance(claim, dict) or set(claim) != {"axis", "statement", "limitations"}:
                raise ValueError("invalid Dataset semantic claim")
            axis = claim["axis"]
            if axis not in DATASET_AXES or axis in seen:
                raise ValueError("unsupported or duplicate Dataset semantic axis")
            seen.add(axis)
            text_value(claim["statement"], 1200)
            text_value(claim["limitations"], 1000)
            claims.append({**claim, "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"})
        return {"dataset_id": native["id"], "status": "PROPOSED" if claims else "UNKNOWN",
                **({"reason": "NO_SUPPORTED_CLAIM"} if not claims else {}),
                "source_definition_sha256": fingerprint_json(native),
                "dataset_catalog_sha256": source["sha256"],
                "semantic_input_sha256": dataset_input(native, sample["members"]),
                "sample_member_ids": [row["id"] for row in sample["members"]],
                "field_catalog_sha256": sample["catalog_sha256"], "sample_count": sample["sample_count"],
                "total_count": sample["total_count"], "sample_complete": sample["sample_complete"],
                "claims": claims, "limitations": decision["limitations"],
                "lineage": lineage, "observations_status": "UNKNOWN"}
