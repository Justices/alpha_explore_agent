"""Pure mechanism evidence projection; no platform or qualification authority."""
import math

from alpha_research.state.fingerprint import fingerprint_json

MEMORY_CONTRACT = "economic_mechanism_memory_v1"
ANNUAL_METRICS = ("sharpe", "returns", "turnover", "pnl")


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def valid_evaluation_rule(rule, design):
    """None is a legitimate declaration that a qualitative rule is not executable."""
    if rule is None:
        return True
    if (not isinstance(rule, dict)
            or set(rule) != {"metric", "basis", "direction", "support_threshold",
                             "falsify_threshold", "min_years"}
            or rule["metric"] not in ANNUAL_METRICS
            or rule["basis"] != ("absolute" if design == "standalone" else "delta_vs_baseline")
            or rule["direction"] not in ("higher", "lower")
            or not finite(rule["support_threshold"]) or not finite(rule["falsify_threshold"])
            or type(rule["min_years"]) is not int or rule["min_years"] < 2):
        return False
    support, falsify = rule["support_threshold"], rule["falsify_threshold"]
    return support > falsify if rule["direction"] == "higher" else support < falsify


def mechanism_key(hypothesis, dataset_id, source_sha):
    """Stable for the same declared mechanism, not a semantic equivalence oracle."""
    return fingerprint_json({
        "dataset_id": dataset_id, "semantic_source_sha256": source_sha,
        "field_ids": sorted(hypothesis["field_ids"]),
        "mechanism": " ".join(hypothesis["mechanism"].split()),
        "expected_sign": hypothesis["expected_sign"],
        "prediction_horizon": hypothesis["prediction_horizon"],
        "graph_edge_ids": sorted(hypothesis["graph_edge_ids"]),
    })


def experiment_outcome(hypothesis, observations):
    """Measure a predeclared annual rule, never generalize to all markets or OOS."""
    stages = ("signal",) if hypothesis["design"] == "standalone" else ("baseline", "mechanism", "control")
    by_stage = {}
    for row in observations:
        if not isinstance(row, dict) or row.get("stage") not in stages or row["stage"] in by_stage:
            return {"status": "INCONCLUSIVE", "reason": "ambiguous_experiment_stage", "measurements": []}
        by_stage[row["stage"]] = row
    if not by_stage:
        return {"status": "PROPOSED", "reason": "no_verified_readback", "measurements": []}
    if set(by_stage) != set(stages):
        return {"status": "TESTED", "reason": "incomplete_verified_family", "measurements": []}
    rule = hypothesis.get("evaluation_rule")
    if rule is None:
        return {"status": "INCONCLUSIVE", "reason": "no_executable_preregistered_rule", "measurements": []}
    if not valid_evaluation_rule(rule, hypothesis["design"]):
        return {"status": "INCONCLUSIVE", "reason": "invalid_preregistered_rule", "measurements": []}
    years = {}
    for stage, row in by_stage.items():
        annual = row.get("annual")
        if not isinstance(annual, dict) or annual.get("status") != "observed":
            return {"status": "INCONCLUSIVE", "reason": "annual_evidence_unavailable", "measurements": []}
        values = {}
        annual_rows = annual.get("years")
        if not isinstance(annual_rows, list) or any(not isinstance(item, dict) for item in annual_rows):
            return {"status": "INCONCLUSIVE", "reason": "annual_metric_unavailable", "measurements": []}
        for item in annual_rows:
            year, value = item.get("year"), item.get(rule["metric"])
            if type(year) is not int or year in values or not finite(value):
                return {"status": "INCONCLUSIVE", "reason": "annual_metric_unavailable", "measurements": []}
            values[year] = value
        years[stage] = values
    common = set(next(iter(years.values())))
    if len(common) < rule["min_years"] or any(set(values) != common for values in years.values()):
        return {"status": "INCONCLUSIVE", "reason": "insufficient_aligned_years", "measurements": []}
    measured = []
    for year in sorted(common):
        value = (years["signal"][year] if rule["basis"] == "absolute"
                 else years["mechanism"][year] - years["baseline"][year])
        if not finite(value):
            return {"status": "INCONCLUSIVE", "reason": "nonfinite_annual_difference", "measurements": []}
        measured.append({"year": year, "value": value})
    if rule["direction"] == "higher":
        support = all(row["value"] >= rule["support_threshold"] for row in measured)
        falsify = all(row["value"] <= rule["falsify_threshold"] for row in measured)
    else:
        support = all(row["value"] <= rule["support_threshold"] for row in measured)
        falsify = all(row["value"] >= rule["falsify_threshold"] for row in measured)
    return {"status": "SUPPORTED" if support else "FALSIFIED" if falsify else "INCONCLUSIVE",
            "reason": "predeclared_annual_rule" if support or falsify else "mixed_annual_evidence",
            "measurements": measured}
