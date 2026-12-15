"""Expression-bound research contracts; declarations are not performance proof."""

RELATIONSHIP_TEXT = (
    "mechanism", "unit_alignment", "time_alignment", "normalization",
    "denominator_risk", "expected_behavior", "failure_criterion", "control_question",
)
SIGNAL_CONTRACT = "signal_hypothesis_v1"
SIGNAL_TEXT = ("prediction_horizon", "evidence_basis")
SIGNAL_STAGES = {"signal", "baseline", "mechanism", "control"}


def _bound(evidence, expression, dataset, fields):
    return (
        isinstance(evidence, dict)
        and evidence.get("expression") == expression
        and evidence.get("dataset_id") == dataset
        and isinstance(evidence.get("field_ids"), list)
        and all(isinstance(f, str) for f in evidence["field_ids"])
        and len(evidence["field_ids"]) == len(set(evidence["field_ids"]))
        and set(evidence["field_ids"]) == set(fields)
        and all(isinstance(evidence.get(k), str) and evidence[k].strip()
                for k in RELATIONSHIP_TEXT)
    )


def valid_signal_hypothesis(evidence, expression, dataset, fields):
    """Require explicit economic intent, exact field binding and variant rationale."""
    return (
        _bound(evidence, expression, dataset, fields)
        and len(fields) >= 1
        and evidence.get("contract") == SIGNAL_CONTRACT
        and isinstance(evidence.get("stage"), str)
        and evidence["stage"] in SIGNAL_STAGES
        and evidence.get("expected_sign") in ("positive", "negative", "conditional")
        and all(isinstance(evidence.get(k), str) and evidence[k].strip()
                for k in (*SIGNAL_TEXT, "hypothesis_id", "component_rationale"))
    )


def valid_relationship(evidence, expression, dataset, fields):
    """Check a declaration's exact binding; this does not verify its hypothesis."""
    if isinstance(evidence, dict) and evidence.get("contract") == SIGNAL_CONTRACT:
        return valid_signal_hypothesis(evidence, expression, dataset, fields)
    return len(fields) >= 2 and _bound(evidence, expression, dataset, fields)
