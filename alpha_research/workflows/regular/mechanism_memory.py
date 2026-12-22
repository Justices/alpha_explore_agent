from alpha_research.knowledge.mechanisms import experiment_outcome
from alpha_research.state.fingerprint import fingerprint_json


HISTORY_SCAN_LIMIT = 24

def _experiments(hypothesis, variants, measured):
    """Evaluate alternatives separately, including a proposed but unread signal."""
    if hypothesis["design"] == "standalone":
        for_variant = [v for v in variants if v["comparison"]["relationship_id"] == hypothesis["id"]]
        if len(for_variant) > 1:
            for variant in for_variant:
                expression = variant["expression"]
                yield expression, [row for row in measured if row["expression"] == expression]
            return
    # Preserve the original identity and joint outcome of comparisons and
    # single-signal observations, including historical publications.
    yield None, measured


def measured_experiments(research_id, batch_id, hypothesis, variants, observations):
    """Keep sibling measurements separate when rebuilding from an ordered batch."""
    key = hypothesis["mechanism_key"]
    relevant = [row for row in observations if row["mechanism_key"] == key
                and row["hypothesis_id"] == hypothesis["id"]]
    identity = [research_id, batch_id, key, hypothesis["id"]]
    for expression, rows in _experiments(hypothesis, variants, relevant):
        yield {"mechanism_key": key, "hypothesis_id": hypothesis["id"], "expression": expression,
               "field_ids": hypothesis["field_ids"], "evaluation_rule": hypothesis["evaluation_rule"],
               "experiment_id": fingerprint_json(identity + ([expression] if expression else [])),
               "observations": rows, **experiment_outcome(hypothesis, rows),
               "conclusion_scope": "preregistered_experiment_only",
               "general_effectiveness_proven": False, "out_of_sample": "unverified"}


def project_incremental_experiments(record):
    rows = []
    for experiment in record["experiments"]:
        if not experiment["observations"]:
            continue
        rows.append({
            **{key: experiment[key] for key in (
                "mechanism_key", "hypothesis_id", "experiment_id", "field_ids",
                "evaluation_rule", "status", "reason", "measurements",
                "conclusion_scope", "general_effectiveness_proven", "out_of_sample",
            )},
            "source_sha256": record["source_sha256"],
            "observations": [
                {key: item[key] for key in (
                    "expression", "alpha_id", "stage", "metrics", "gate_status",
                    "gate_failures", "source_ref", "results_sha256", "receipt_sha256",
                )}
                for item in experiment["observations"]
            ],
        })
    return rows[-6:]

_DYNAMIC_FIELD_KEYS = frozenset(("coverage", "dateCoverage", "userCount", "alphaCount", "valueScore"))

def _compatible_field_definitions(current, prior, field_ids):
    """Compare only stable, captured source definitions for the experiment's fields.

    A changed sample pool or refreshed screening statistics must not erase
    a historical observation. Missing or changed semantic metadata is not
    silently treated as equivalent. This is advisory compatibility, not proof
    that distributions or the data vintage are unchanged.
    """
    if (current["dataset_id"] != prior["dataset_id"]
            or current["scope"] != prior["scope"]
            or current["dataset_description"] != prior["dataset_description"]):
        return False
    def definitions(source):
        return {row["id"]: {key: value for key, value in row.items() if key not in _DYNAMIC_FIELD_KEYS}
                for row in source["fields"]}
    left, right = definitions(current), definitions(prior)
    return bool(field_ids) and all(
        field in left and field in right and left[field] == right[field]
        for field in field_ids)
