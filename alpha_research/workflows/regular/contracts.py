"""Pure Regular request and receipt conversions; no service state."""


FIXED_FIELD_PACKET_SIZE = 10


def platform_settings(scope, *, probe=False):
    return {
        "instrument_type": "EQUITY",
        "region": scope["region"], "universe": scope["universe"],
        "delay": scope["delay"], "decay": 0 if probe else scope["decay"],
        "neutralization": "NONE" if probe else scope["neutralization"],
        "truncation": scope["truncation"],
        "pasteurization": scope["pasteurization"],
        "unit_handling": scope["unit_handling"],
        "nan_handling": scope["nan_handling"],
        "language": "FASTEXPR", "visualization": False,
        **({"test_period": scope["test_period"]}
           if scope.get("test_period") is not None else {}),
        "max_trade": scope["max_trade"],
    }


def has_complete_runner_research(research):
    required = ("idea", "data_rationale", "operator_rationale",
                "field_relationship", "settings_rationale",
                "expected_behavior", "failure_criterion")
    return (isinstance(research, dict) and all(
        isinstance(research.get(key), str) and research[key].strip()
        for key in required))


def production_runner_variant(proposal, variant, dataset_id, index):
    if "field_id" in variant:
        return {"name": f"variant_{index}", "expression": variant["expression"],
                "dataset": dataset_id, "research": variant["research"]}
    return {
        "name": f"variant_{index}", "expression": variant["expression"], "dataset": dataset_id,
        "research": {
            "idea": proposal["hypothesis"].strip() + " Variant rationale: " + variant["reason"].strip(),
            "data_rationale": proposal["data_rationale"].strip(),
            "operator_rationale": proposal["operator_rationale"].strip(),
            "field_relationship": proposal["field_relationship"].strip(),
            "settings_rationale": proposal["settings_rationale"].strip(),
            "expected_behavior": proposal["expected_sign"].strip(),
            "failure_criterion": proposal["failure_criterion"].strip(),
        },
    }
