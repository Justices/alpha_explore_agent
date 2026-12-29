"""One recorded decision for exactly one object, with no implicit resampling."""
from alpha_research.domain.profile_semantic_schema import TASKS, ENTITIES
from alpha_research.knowledge.cognition_discovery import CognitionDecisionPort, discovery_result
from alpha_research.knowledge.profile_semantics import body_for


def discover_object(decisions: CognitionDecisionPort, key, inputs, model_sha):
    if inputs["missing"]:
        return body_for(key, inputs, model_sha)
    decision, lineage = discovery_result(decisions, TASKS[ENTITIES[key.kind]], inputs["context"])
    return body_for(key, inputs, model_sha, decision, lineage)
