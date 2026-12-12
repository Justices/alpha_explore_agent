"""Compact, read-only feedback from settled platform observations.

This is deliberately not qualification, causal attribution or an OS claim.
The dispatcher calls it only after the original receipt has been accepted.
"""
import math

from alpha_research.simulation.matching import SETTING_KEYS

METRICS = ("sharpe", "fitness", "returns", "turnover", "drawdown", "margin")


def observed_signal_rows(intent, raw, receipt_ref):
    if (not isinstance(intent, dict) or intent.get("status") != "READ_BACK"
            or not isinstance(raw, dict)):
        return []
    variants = (intent.get("request") or {}).get("variants")
    rows = raw.get("alpha_results")
    settings = intent.get("settings")
    ids = intent.get("alpha_ids")
    if (not isinstance(variants, list) or not isinstance(rows, list)
            or not isinstance(settings, dict) or not isinstance(ids, list)
            or len(variants) != len(rows) or len(ids) != len(rows)):
        return []
    expected_settings = {SETTING_KEYS.get(key, key): value for key, value in settings.items()}
    observations = []
    for variant, row, alpha_id in zip(variants, rows, ids):
        if not isinstance(variant, dict) or not isinstance(row, dict):
            continue
        expression = variant.get("expression")
        details = row.get("details")
        if not isinstance(details, dict) or row.get("success") is not True:
            continue
        actual_settings = details.get("settings")
        regular = details.get("regular")
        if (not isinstance(expression, str) or not expression
                or not isinstance(alpha_id, str) or not alpha_id
                or row.get("alpha_id") != alpha_id or details.get("id") != alpha_id
                or row.get("expression") != expression
                or not isinstance(regular, dict) or regular.get("code") != expression
                or not isinstance(actual_settings, dict)
                or any(actual_settings.get(key) != value for key, value in expected_settings.items())):
            continue
        evidence = (variant.get("research") or {}).get("relationship_evidence")
        if not isinstance(evidence, dict) or evidence.get("contract") != "signal_hypothesis_v1":
            continue
        raw_metrics = details.get("is")
        if not isinstance(raw_metrics, dict):
            continue
        metrics = {key: raw_metrics[key] for key in METRICS if key in raw_metrics
                   and type(raw_metrics[key]) in (int, float) and math.isfinite(raw_metrics[key])}
        if not metrics:
            continue
        observations.append({
            "source": "verified_readback_pre_qualification", "sample": "IS",
            "alpha_id": alpha_id, "expression": expression,
            "hypothesis_id": evidence.get("hypothesis_id"), "stage": evidence.get("stage"),
            **({"mechanism_key": evidence["mechanism_key"]} if "mechanism_key" in evidence else {}),
            "metrics": metrics, "evidence_ref": receipt_ref,
            "qualification": "not_evaluated", "causal_effect_proven": False,
        })
    return observations
