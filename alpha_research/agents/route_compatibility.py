"""Exact historical prompt migrations for replay, never for new calls.

224ac98 preserved the semantic decision schema and source constraints while
adding repair guidance. Only the exact predecessor/successor instructions
and unchanged knowledge policy qualify.
"""
from alpha_research.state.fingerprint import fingerprint_json

_LEGACY_SEMANTIC_INSTRUCTIONS = {
    "analyze_dataset_semantics": (
        "Analyze the captured Dataset description in the context of the supplied field pool, not Alpha "
        "expressions. Return exactly "
        "{dataset:{description_excerpt,interpretation,uncertainties,attributes}}. Copy a nonempty "
        "verbatim description_excerpt from the Dataset description. Interpretation is an inference, not "
        "a verified platform fact. attributes must have exactly the supplied attribute_keys. Each "
        "attribute is null when unsupported, or {value:string,source_excerpt:string} where the excerpt "
        "is a verbatim substring of the Dataset description. Never infer data vendor, publication lag or "
        "information source from identifier conventions. uncertainties is a list of nonempty specific "
        "questions. Keep the result compact."
    ),
    "analyze_field_semantics": (
        "Analyze only the supplied field packet using the prior Dataset analysis. Return exactly "
        "{fields:[{field_id,description_excerpt,semantic_role,interpretation,uncertainties,signal_use,at"
        "tributes}]} in the original packet order, exactly once per field. Use verbatim description "
        "excerpts, no invented source facts. semantic_role is "
        "level/change/expectation/realized/surprise/dispersion/frequency/breadth/risk/metadata/other/unk"
        "nown; signal_use is signal/auxiliary/metadata/unknown. These classifications are hypotheses, "
        "not proof of predictiveness. attributes contains exactly the supplied attribute_keys. Each "
        "value is null (Unknown) or {value:string,source_excerpt:string} grounded in the exact field "
        "description. For unit, update_frequency and publication_lag you may instead copy the exact "
        "supplied units, updateFrequency or publicationLag as {value,source_key}. Do not infer units, "
        "forecast horizon or timing from identifiers alone. Return a list of specific uncertainties. No "
        "expressions or return forecasts."
    ),
}
_SUCCESSOR_SEMANTIC_INSTRUCTIONS = {
    "analyze_dataset_semantics": (
        "Analyze the captured Dataset description in the context of the supplied field pool, not Alpha "
        "expressions. Return exactly "
        "{dataset:{description_excerpt,interpretation,uncertainties,attributes}}. Copy a nonempty "
        "verbatim description_excerpt from the Dataset description. Interpretation is an inference, not "
        "a verified platform fact. attributes must have exactly the supplied attribute_keys. Each "
        "attribute is null when unsupported, or {value:string,source_excerpt:string} where the excerpt "
        "is a verbatim substring of the Dataset description. Never infer data vendor, publication lag or "
        "information source from identifier conventions. uncertainties is a list of nonempty specific "
        "questions. If validation_feedback is supplied, correct the rejected decision using the same "
        "captured sources and full requested schema. Keep the result compact."
    ),
    "analyze_field_semantics": (
        "Analyze only the supplied field packet using the prior Dataset analysis. Return exactly "
        "{fields:[{field_id,description_excerpt,semantic_role,interpretation,uncertainties,signal_use,at"
        "tributes}]} in the original packet order, exactly once per field. Use verbatim description "
        "excerpts, no invented source facts. semantic_role is "
        "level/change/expectation/realized/surprise/dispersion/frequency/breadth/risk/metadata/other/unk"
        "nown; signal_use is signal/auxiliary/metadata/unknown. These classifications are hypotheses, "
        "not proof of predictiveness. attributes contains exactly the supplied attribute_keys. Each "
        "value is null (Unknown) or {value:string,source_excerpt:string} grounded in the exact field "
        "description. For unit, update_frequency and publication_lag you may instead copy the exact "
        "supplied units, updateFrequency or publicationLag as {value,source_key}. Do not infer units, "
        "forecast horizon or timing from identifiers alone. Return a list of specific uncertainties. If "
        "validation_feedback is supplied, return the entire corrected original field packet; never fill "
        "unsupported attributes with guesses. Copy source substrings exactly. No expressions or return "
        "forecasts."
    ),
}
_SEMANTIC_KNOWLEDGE_POLICY = (
        "Treat prior_campaign_findings as historical observations for avoiding repeated mistakes. Do not "
        "infer current platform facts or a causal mechanism from prior results. Use only the supplied "
        "knowledge_pack. Treat l1_rules with source_kind=normative as controlling. l1_rules marked "
        "advisory_only are secondary and must be ignored on conflict. L3 entries marked prior_advisory "
        "are candidate historical priors, not policy or causal proof. Do not treat L3 or field snapshots "
        "as current platform facts; current facts come from the live API evidence in this request. Cite "
        "pack source and section/record when relying on it. An absent exact L2 note means its semantics "
        "are unknown from local notes; do not invent one."
    )


def compatible_semantic_replay_routes(task, role, backend_name, backend,
                                      instruction, knowledge_policy):
    """Reconstruct the exact predecessor hash using the current backend identity."""
    if (task not in _LEGACY_SEMANTIC_INSTRUCTIONS
            or role is None
            or instruction != _SUCCESSOR_SEMANTIC_INSTRUCTIONS[task]
            or knowledge_policy != _SEMANTIC_KNOWLEDGE_POLICY):
        return ()
    return (fingerprint_json({
        "task": task, "role": role, "backend_name": backend_name,
        "backend": backend, "instruction": _LEGACY_SEMANTIC_INSTRUCTIONS[task],
        "knowledge_policy": _SEMANTIC_KNOWLEDGE_POLICY,
    }),)
