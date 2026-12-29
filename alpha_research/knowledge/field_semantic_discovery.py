"""Optional per-field economic semantics over one frozen platform partition.

Every model result remains an inferred proposal. Raw distribution, timing and
predictive performance stay unknown without separately verified observations.
"""
from alpha_research.knowledge.cognition_discovery import discovery_result, evidence_limitations, sample_context
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.knowledge.semantic_claims import PROFILE_AXES
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.semantic_inputs import field_input


class FieldSemanticDiscovery:
    def __init__(self, decisions):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        if (partition.get("cognition_schema_version") != 3
                or partition["evidence"]["kind"] != "field_catalog"):
            raise ValueError("field semantics require frozen v3 field evidence")
        sample = sample_context(partition, maximum=maximum)
        rows = {row["id"]: row for row in partition["rows"]}
        output = []
        for member in sample["members"]:
            field_id = member["id"]
            source_sha = fingerprint_json(rows[field_id])
            if not any(isinstance(member.get(name), str) and member[name].strip()
                       for name in ("description", "name")):
                output.append({"field_id": field_id, "status": "UNKNOWN",
                               "reason": "DESCRIPTION_UNAVAILABLE", "source_definition_sha256": source_sha})
                continue
            context = {"scope": sample["scope"], "dataset_id": sample["target"],
                       "catalog_sha256": sample["catalog_sha256"], "field": member,
                       "source_definition_sha256": source_sha}
            decision, lineage = discovery_result(self.decisions, "discover_field_semantics_v1", context)
            if set(decision) != {"claims", "limitations"} or not isinstance(decision["claims"], list):
                raise ValueError("invalid field semantic decision")
            if len(decision["claims"]) > len(PROFILE_AXES):
                raise ValueError("field semantic claim limit exceeded")
            evidence_limitations(decision["limitations"])
            seen, claims = set(), []
            for claim in decision["claims"]:
                if not isinstance(claim, dict) or set(claim) != {"axis", "statement", "limitations"}:
                    raise ValueError("invalid field semantic claim")
                axis = claim["axis"]
                if axis not in PROFILE_AXES or axis in seen:
                    raise ValueError("invalid or duplicate field semantic axis")
                seen.add(axis)
                text_value(claim["statement"], 1200)
                text_value(claim["limitations"], 1000)
                claims.append({**claim, "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"})
            output.append({"field_id": field_id, "status": "PROPOSED" if claims else "UNKNOWN",
                           "source_definition_sha256": source_sha, "claims": claims,
                           "semantic_input_sha256": field_input(rows[field_id]),
                           **({"reason": "NO_SUPPORTED_CLAIM"} if not claims else {}),
                           "limitations": decision["limitations"], "lineage": lineage,
                           "observations_status": "UNKNOWN"})
        return {"items": output, "sample_count": sample["sample_count"],
                "total_count": sample["total_count"], "sample_complete": sample["sample_complete"]}
