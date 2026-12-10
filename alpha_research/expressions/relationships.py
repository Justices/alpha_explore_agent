"""Expression-bound research contracts and structural fingerprints."""


RELATIONSHIP_TEXT = (
    "mechanism", "unit_alignment", "time_alignment", "normalization",
    "denominator_risk", "expected_behavior", "failure_criterion", "control_question",
)


def valid_relationship(evidence, expression, dataset, fields):
    """Check a declaration's exact binding; this does not verify its hypothesis."""
    return (
        isinstance(evidence, dict)
        and evidence.get("expression") == expression
        and evidence.get("dataset_id") == dataset
        and isinstance(evidence.get("field_ids"), list)
        and all(isinstance(f, str) for f in evidence["field_ids"])
        and len(evidence["field_ids"]) == len(set(evidence["field_ids"]))
        and set(evidence["field_ids"]) == set(fields)
        and len(fields) >= 2
        and all(isinstance(evidence.get(k), str) and evidence[k].strip()
                for k in RELATIONSHIP_TEXT)
    )
