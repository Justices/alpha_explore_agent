"""Historical observations and predeclared hypotheses, not causal attribution."""
import math


def finite_metrics(values):
    if not isinstance(values, dict):
        return {}
    return {key: values[key] for key in ("sharpe", "fitness", "returns", "turnover", "drawdown", "margin")
            if type(values.get(key)) in (int, float) and math.isfinite(values[key])}


def experiment_interpretation(proposal, metrics, source_details=None):
    hypothesis = {key: proposal[key] for key in ("hypothesis", "rationale", "failure_criterion")
                  if isinstance(proposal.get(key), str) and proposal[key].strip()}
    experiment = proposal.get("experiment")
    if isinstance(experiment, dict):
        hypothesis["experiment"] = {key: experiment[key] for key in
            ("target_category", "expected_effect", "acceptable_tradeoffs", "falsification")
            if isinstance(experiment.get(key), str)}
    baseline = finite_metrics(source_details.get("is")) if isinstance(source_details, dict) else {}
    return {"predeclared": {"evidence_kind": "SEMANTIC_INFERRED", "claims": hypothesis},
            "observed": {"evidence_kind": "OBSERVED", "sample": "IS", "metrics": metrics},
            "source_snapshot_metrics": baseline,
            "comparison_status": "NOT_VERIFIED_COMPARABLE" if baseline else "NO_BASELINE",
            "interpretation_status": "UNRESOLVED",
            "next_question": "Test the predeclared mechanism against matched sample and counterfactual evidence.",
            "causal_effect_proven": False, "qualification_authority": False}
