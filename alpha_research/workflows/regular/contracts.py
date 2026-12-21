"""Pure Regular request and receipt conversions; no service state."""

from alpha_research.workflows.regular.errors import ResearchError


FIXED_FIELD_PACKET_SIZE = 10


def use_fixed_field_packets(decisions, task):
    """Only a decision adapter with an explicit preference changes the default."""
    preference = getattr(decisions, "prefers_fixed_field_packets", None)
    return callable(preference) and preference(task) is True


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


def normalize_runner_result(result):
    rows = result.get("results") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise ResearchError("platform simulation returned no result rows")
    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            normalized.append(row)
            continue
        item = dict(row)
        if not isinstance(item.get("details"), dict):
            raise ResearchError("simulation result lacks its platform readback")
        normalized.append(item)
    return {
        "alpha_results": normalized,
        "runner": result.get("runner") if isinstance(result, dict) else None,
    }


def saved_research_id(context):
    value = context.get("research_id") if isinstance(context, dict) else None
    if not isinstance(value, str) or not value:
        raise ResearchError("saved batch lacks its research identity")
    return value


def verified_runner(intent, batch_dir, context, label, variants, settings):
    """Require an exact frozen request and platform binding for readback or replay."""
    runner = {
        "case_key": context.platform_binding.case_key,
        "run_id": context.platform_binding.run_id,
        "batch_id": batch_dir.name,
        "label": label,
    }
    request = {
        "variants": variants,
        "dataset_id": context.dataset_id,
        "label": label,
    }
    if (
        intent["request"] != request
        or intent["settings"] != settings
        or intent["metadata"].get("runner") != runner
        or intent["run_id"] != runner["run_id"]
        or intent["batch_id"] != batch_dir.name
        or intent["workflow"]
        != ("regular" if label == "production" else "diagnostic")
    ):
        raise ResearchError(
            "simulation intent differs from locked research evidence"
        )
    return runner
