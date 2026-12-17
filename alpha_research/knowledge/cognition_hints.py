"""Bounded, optional cross-domain knowledge projection for a new frozen task.

Only current, exact catalog-bound knowledge is included. A partial scan,
missing store or stale knowledge is not a failure of platform admission.
"""
from typing import Protocol
from alpha_research.knowledge.intelligence_contracts import KnowledgeReader, digest_value
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.knowledge.profile_query import profile_hints
from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
from alpha_research.knowledge.research_asset_hints import ResearchAssetHints
from alpha_research.state.fingerprint import canonical_json_bytes


class DirectionReader(Protocol):
    def directions(self, partition, *, after=None, limit=25) -> dict: ...


class CognitionHints:
    def __init__(self, taxonomy: KnowledgeReader, directions: DirectionReader, *, feedback=None, native_feedback=None):
        self.taxonomies = TaxonomyQuery(taxonomy)
        self.knowledge = taxonomy
        self.field_semantics = FieldSemanticQuery(taxonomy)
        self.assets = ResearchAssetHints(directions)
        self.directions = directions
        self.feedback = feedback
        self.native_feedback = native_feedback

    def read(self, partition, workflow):
        if partition["evidence"]["kind"] != "field_catalog":
            return {"status": "NOT_APPLICABLE", "items": []}
        try:
            if workflow == "research_cognition":
                result = self.taxonomies.read(partition, "dataset_taxonomy")
                classification = result["research_classification"]
                objects = profile_hints(self.knowledge, partition, result)
                if result["taxonomy_status"] != "PROPOSED" or classification is None:
                    return self._with_feedback(partition, workflow, {
                        "status": "PARTIAL" if objects else result["taxonomy_status"], "items": objects})
                groups = [{"axis": row["axis"], "label": row["label"], "count": row["count"],
                           "member_ids": row["member_ids"][:12]}
                          for row in classification["groups"][:24]]
                payload = {"status": "AVAILABLE", "items": [{"kind": "dataset_taxonomy",
                    "sha256": digest_value(result["taxonomy_sha256"]), "evidence_kind": "SEMANTIC_INFERRED",
                    "groups": groups, "classified_count": classification["classified_count"],
                    "scanned_count": classification["scanned_count"]}, *objects],
                    "partial": len(classification["groups"]) > 24 or any(row["count"] > 12 for row in groups)}
            elif workflow == "data_cognition":
                result = self.directions.directions(partition, limit=8)
                items = []
                for row in result["items"]:
                    if row["status"] != "AVAILABLE":
                        continue
                    direction = row["direction"]
                    items.append({"kind": "research_direction", "id": row["direction_id"],
                                  "sha256": digest_value(row["sha256"]), "evidence_kind": "SEMANTIC_INFERRED",
                                  "mechanism": direction["mechanism"][:500],
                                  "field_roles": [{"role": role["role"], "information_type": role["information_type"],
                                                   "candidate_fields": role["candidate_fields"][:8]}
                                                  for role in direction["field_roles"][:8]]})
                partial = bool(result["next_cursor"] or result["unavailable_records"]
                               or any(row["status"] != "AVAILABLE" for row in result["items"]))
                payload = {"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND",
                           "items": items, "partial": partial}
            else:
                raise ValueError("unknown cognition workflow")
            return self._with_feedback(partition, workflow, payload)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}

    def _with_feedback(self, partition, workflow, payload):
        if workflow == "research_cognition":
            try:
                semantics = self.field_semantics.hints(partition, partition["rows"])
            except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                semantics = {"status": "UNAVAILABLE", "items": [], "partial": True}
            if semantics["items"]:
                payload = {**payload, "items": payload["items"] + semantics["items"],
                           "status": "PARTIAL" if payload["status"] != "AVAILABLE" or semantics["partial"]
                           else "AVAILABLE"}
            assets = self.assets.read(partition, {row["id"] for row in partition["rows"]})
            if assets["items"]:
                payload = {**payload, "items": payload["items"] + assets["items"],
                           "status": "PARTIAL" if payload["status"] != "AVAILABLE" or assets["partial"]
                           else "AVAILABLE"}
        if self.feedback is not None:
            kind = "data_feedback" if workflow == "data_cognition" else "research_feedback"
            result = self.feedback.read(partition, kind)
            payload = {**payload, "feedback": result}
        if workflow == "research_cognition" and self.native_feedback is not None:
            evidence = partition["evidence"]
            identity = {key: evidence[key] for key in ("account_namespace", "origin")}
            history = self.native_feedback.read(evidence["scope"], identity)
            payload = {**payload, "scope_history": {**history, "dataset_evidence": False,
                                                   "scope_only": True}}
        if len(canonical_json_bytes(payload)) > 12000:
            return {"status": "PARTIAL", "items": [], "reason": "PROJECTION_BYTE_LIMIT"}
        return payload
