"""Explicit incremental taxonomy refresh, using existing rules and publication.

A new directory snapshot is never silently substituted into a frozen task.
Only members with identical rule inputs and an unchanged rule version reuse
assignments. A legacy record lacking member inputs is classified in full.
"""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, KnowledgeReader, EvidencePublisher, proposal, predecessor_digest
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.classified_profiles import classified_profiles
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery


class TaxonomyRefresh:
    def __init__(self, knowledge: KnowledgeReader, publisher: EvidencePublisher, verify=None):
        self.knowledge = knowledge
        self.publisher = publisher
        self.verify = verify

    def refresh(self, partition, kind, *, expected, producer):
        digest = predecessor_digest(expected)
        if (partition["evidence"].get("retained") is not True
                or partition["evidence"]["sha256"] != partition["snapshot_sha256"]):
            raise ValueError("exact retained refresh evidence required")
        key = KnowledgeKey.from_evidence(partition["evidence"], kind, "default")
        previous = self.knowledge.latest(key)
        if (previous["status"] != "AVAILABLE" or previous["sha256"] != digest
                or isinstance(expected, dict) and previous.get("publication_no") != expected["publication_no"]):
            return {"status": "CONFLICT", "current": previous.get("sha256")}
        record = previous["record"]
        body = record["body"]
        same = record["evidence"]["sha256"] == partition["snapshot_sha256"]
        if (same and "classified_profiles" in body
                and (kind != "dataset_taxonomy" or "field_members" in body["classified_profiles"])
                and TaxonomyQuery.project(partition, kind, previous)["taxonomy_status"] == "PROPOSED"):
            return {"status": "UNCHANGED", "sha256": digest,
                    "classification": body["classification"], "reused": len(partition["rows"]),
                    "classified": 0, "removed": 0, "added": 0}
        taxonomy = Taxonomy(**body["specification"])
        rows = partition["rows"]
        inputs = taxonomy.member_inputs(rows)
        previous_inputs = {} if same else body.get("member_inputs", {})
        old = body["classification"]
        assignments = old["assignments"]
        if old["rule_version"] != taxonomy.version:
            raise ValueError("stored taxonomy rule version mismatch")
        historical_status = "NOT_CHECKED"
        if self.verify is not None:
            try:
                historical_status = self.verify(record["evidence"])["status"]
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                historical_status = "UNAVAILABLE"
            if historical_status != "VERIFIED_HISTORICAL":
                previous_inputs = {}
        reusable = {key for key, value in inputs.items()
                    if previous_inputs.get(key) == value and key in assignments}
        merged = {row["id"]: assignments[row["id"]] if row["id"] in reusable else taxonomy.assign(row)
                  for row in rows}
        result = taxonomy.summarize(merged)
        updated = {"specification": taxonomy.specification(), "classification": result,
                   "member_inputs": inputs, "previous_version": digest}
        if "discovery" in body:
            updated["discovery"] = body["discovery"]
        updated["classified_profiles"] = classified_profiles(
            key, partition["evidence"], taxonomy, result, rows, discovery=updated.get("discovery"))
        receipt = self.publisher.publish(key, proposal(key, partition["evidence"], updated, producer),
                                         expected=expected)
        return {**receipt, "classification": result, "reused": len(reusable),
                "classified": len(rows) - len(reusable), "removed": len(set(assignments) - set(inputs)),
                "added": len(set(inputs) - set(assignments)),
                "prior_evidence_status": historical_status}
