"""Independent platform-bound research direction proposals.

A direction is an economic hypothesis, not an executable expression or
validated signal. No data cognition task is required and no model/simulation
is invoked by this publication use case.
"""
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, EvidencePublisher, KnowledgeKey, proposal, text_value,
)


def direction_body(value, field_ids):
    keys = {"name", "mechanism", "hypothesis", "falsification", "field_roles", "methods"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("invalid research direction shape")
    for key in ("name", "mechanism", "hypothesis", "falsification"):
        text_value(value[key], 2000)
    roles = value["field_roles"]
    if not isinstance(roles, list) or not 1 <= len(roles) <= 32:
        raise ValueError("research direction field roles required")
    labels = set()
    for role in roles:
        if not isinstance(role, dict) or set(role) != {"role", "information_type", "candidate_fields"}:
            raise ValueError("invalid field role")
        label = text_value(role["role"], 120)
        text_value(role["information_type"])
        if label in labels:
            raise ValueError("duplicate research field role")
        labels.add(label)
        candidates = role["candidate_fields"]
        if not isinstance(candidates, list) or len(candidates) > 100 or any(
                not isinstance(candidate, str) or candidate not in field_ids for candidate in candidates):
            raise ValueError("candidate field is not available in Dataset")
    methods = value["methods"]
    if not isinstance(methods, list) or not 1 <= len(methods) <= 32:
        raise ValueError("research methods required")
    for method in methods:
        text_value(method)
    return {**value, "execution_status": "UNVERIFIED",
            "validation_status": "PROPOSED"}


class ResearchIntelligence:
    def __init__(self, fields: RetainedFieldDirectory, publisher: EvidencePublisher):
        self.fields, self.publisher = fields, publisher

    def publish_direction(self, *, region, delay, universe, dataset_id, direction_id,
                          direction, producer, expected=None):
        partition = self.fields.field_partition(region=region, delay=delay, universe=universe,
                                                dataset_id=dataset_id, retain=True)
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, "research_direction", direction_id)
        if key.scope != {"region": region, "delay": delay, "universe": universe} or key.dataset_id != dataset_id:
            raise ValueError("research partition identity mismatch")
        return publish_direction(self.publisher, key, evidence, partition["rows"], direction,
                                 producer, expected)


def publish_direction(publisher, key, evidence, rows, direction, producer, expected, *, discovery=None):
    body = direction_body(direction, {row["id"] for row in rows})
    if discovery is not None:
        body["discovery"] = discovery
    record = proposal(key, evidence, body, producer)
    return {**publisher.publish(key, record, expected=expected), "direction": body}
