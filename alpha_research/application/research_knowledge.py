"""Capture optional cognition at new research boundaries via existing pinned facts.

No new catalog fetch or model call is allowed. Consumers persist the returned
projection in their existing immutable input evidence.
"""
from typing import Protocol
from alpha_research.knowledge.cognition_hints import CognitionHints
from alpha_research.knowledge.feedback_hints import FeedbackHints
from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
from alpha_research.knowledge.research_asset_hints import ResearchAssetHints
from alpha_research.knowledge.research_hint_projection import project_research_hints
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


class PinnedPartitionReader(Protocol):
    def call(self, command, **params): ...


class ResearchKnowledge:
    def __init__(self, knowledge, gateway: PinnedPartitionReader | None = None, *, verify=None):
        self.hints = CognitionHints(knowledge, knowledge)
        self.feedback = FeedbackHints(knowledge, verify=verify)
        self.field_semantics = FieldSemanticQuery(knowledge)
        self.assets = ResearchAssetHints(knowledge)
        self.gateway = gateway
        self.knowledge = knowledge

    def capture(self, *, scope, dataset_id, binding, fields):
        try:
            scope = {key: scope[key] for key in ("region", "delay", "universe")}
            partition = self.gateway.call("get_pinned_field_evidence", **scope, dataset_id=dataset_id,
                                          **binding.parameters)
            if partition.get("status") != "AVAILABLE":
                return {"status": "NOT_FOUND", "items": []}
            if partition["scope"] != scope or partition["evidence"]["dataset_id"] != dataset_id:
                raise ValueError("knowledge partition identity differs from research scope")
            actual = {row["id"]: fingerprint_json(row) for row in partition["rows"]}
            allowed = {row["id"] for row in fields}
            if any(actual.get(row["id"]) != fingerprint_json(row) for row in fields):
                return {"status": "PARTIAL", "items": [], "reason": "FIELD_DEFINITION_MISMATCH"}
            data = self.hints.read(partition, "research_cognition")
            research = self.hints.read(partition, "data_cognition")
            feedback = self.feedback.read(partition, "research_feedback", field_ids=allowed)
            try:
                semantics = self.field_semantics.hints(partition, fields)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                semantics = {"status": "UNAVAILABLE", "items": []}
            assets = self.assets.read(partition, allowed)
            items = data["items"] + research["items"] + feedback["items"] + semantics["items"] + assets["items"]
            statuses = {"data": data["status"], "research": research["status"],
                        "feedback": feedback["status"], "field_semantics": semantics["status"],
                        "research_assets": assets["status"]}
            partial = any(status in {"PARTIAL", "STALE", "UNAVAILABLE"} for status in statuses.values())
            result = project_research_hints({"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND",
                "items": items, "catalog_sha256": partition["snapshot_sha256"],
                "sources": statuses, "advisory_only": True}, allowed)
            if not result["items"] and result["status"] == "AVAILABLE":
                result["status"] = "NOT_FOUND"
            if len(canonical_json_bytes(result)) > 12000:
                return {"status": "PARTIAL", "items": [], "reason": "PROJECTION_BYTE_LIMIT"}
            return result
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}

    def capture_profiles(self, *, scope, dataset_id, fields, profiles):
        """Preview advisory items from a single retained catalog before the seed is sealed.

        Generation verifies this source against the transaction's actual field selection.
        A missing profile cannot create a research gate.
        """
        unavailable = {"status": "UNAVAILABLE", "items": [], "advisory_only": True}
        if not profiles:
            return {**unavailable, "status": "NOT_FOUND", "reason": "NO_CONSUMED_FIELD_PROFILE"}
        try:
            scope = {key: scope[key] for key in ("region", "delay", "universe")}
            allowed = {row["id"] for row in fields}
            sources = []
            for field_id, record in profiles.items():
                source = record["evidence"]
                if (field_id not in allowed or source["kind"] != "field_catalog"
                        or source["dataset_id"] != dataset_id or source["scope"] != scope
                        or source["retained"] is not True):
                    return {**unavailable, "reason": "PROFILE_SCOPE_MISMATCH"}
                sources.append(source)
            evidence = sources[0]
            if any(source != evidence for source in sources):
                return {**unavailable, "reason": "PROFILE_SOURCE_MISMATCH"}
            rows = self.knowledge.verified(evidence)
            actual = {row["id"]: fingerprint_json(row) for row in rows}
            if any(actual.get(row["id"]) != fingerprint_json(row) for row in fields):
                return {**unavailable, "reason": "FIELD_DEFINITION_MISMATCH"}
            partition = {"scope": scope, "rows": rows, "evidence": evidence,
                         "snapshot_sha256": evidence["sha256"]}
            # Field semantics are already supplied by consume_fields. Do not
            # rescan thousands of fields or duplicate the existing profiles.
            directions = self.hints.read(partition, "data_cognition")
            assets = self.assets.read(partition, allowed)
            feedback = self.feedback.read(partition, "research_feedback", field_ids=allowed)
            statuses = {"directions": directions["status"], "assets": assets["status"], "feedback": feedback["status"]}
            result = project_research_hints({
                "status": "PARTIAL" if any(v not in ("AVAILABLE", "NOT_FOUND") for v in statuses.values())
                    else "AVAILABLE",
                "items": directions["items"] + assets["items"] + feedback["items"], "advisory_only": True,
                "catalog_sha256": evidence["sha256"], "source_sha256": fingerprint_json(evidence),
                "sources": statuses,
            }, allowed)
            if result["items"]:
                result["reference_format"] = (
                    "Only for knowledge used by a variant, supply knowledge_refs on that variant. "
                    "Each entry needs the supplied kind, id and sha256 and a short impact explaining "
                    "which hypothesis, control or setting it informed.")
            if not result["items"] and result["status"] == "AVAILABLE":
                result["status"] = "NOT_FOUND"
            if len(canonical_json_bytes(result)) > 12000:
                return {**unavailable, "status": "PARTIAL", "reason": "PROJECTION_BYTE_LIMIT"}
            return result
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            return unavailable
