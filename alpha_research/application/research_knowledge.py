"""Capture optional cognition at new research boundaries via existing pinned facts.

No new catalog fetch or model call is allowed. Consumers persist the returned
projection in their existing immutable input evidence.
"""
from typing import Protocol
from alpha_research.knowledge.cognition_hints import CognitionHints
from alpha_research.knowledge.feedback_hints import FeedbackHints
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


class PinnedPartitionReader(Protocol):
    def call(self, command, **params): ...


class ResearchKnowledge:
    def __init__(self, knowledge, gateway: PinnedPartitionReader, *, verify=None):
        self.hints = CognitionHints(knowledge, knowledge)
        self.feedback = FeedbackHints(knowledge, verify=verify)
        self.gateway = gateway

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
            items = []
            for item in data["items"]:
                groups = [{**group, "member_ids": [x for x in group["member_ids"] if x in allowed]}
                          for group in item["groups"]]
                items.append({**item, "groups": groups})
            for item in research["items"]:
                roles = [{**role, "candidate_fields": [x for x in role["candidate_fields"] if x in allowed]}
                         for role in item["field_roles"]]
                items.append({**item, "field_roles": roles})
            feedback = self.feedback.read(partition, "research_feedback", field_ids=allowed)
            items.extend(feedback["items"])
            result = {"status": "AVAILABLE" if items else "NOT_FOUND", "items": items,
                      "catalog_sha256": partition["snapshot_sha256"],
                      "sources": {"data": data["status"], "research": research["status"],
                                  "feedback": feedback["status"]},
                      "advisory_only": True}
            if len(canonical_json_bytes(result)) > 12000:
                return {"status": "PARTIAL", "items": [], "reason": "PROJECTION_BYTE_LIMIT"}
            return result
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}
