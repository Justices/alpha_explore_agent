"""Compact, read-only feedback from settled platform observations.

Observations are not causal attribution or an OS claim. A later qualification
snapshot may be attached only after its exact saved gate has been checked.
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


def qualified_feedback_rows(rows, gate, gate_ref, gate_sha256):
    """Attach historical, evidence-bound gate observations to matched rows."""
    output = []
    for row in rows:
        verdict = gate.get(row.get("alpha_id")) if isinstance(gate, dict) else None
        if not isinstance(verdict, dict) or not isinstance(verdict.get("status"), str):
            output.append(dict(row))
            continue
        def codes(key):
            values = verdict.get(key)
            return [value[:128] for value in values if isinstance(value, str)][:12] if isinstance(values, list) else []
        output.append({
            **row, "source": "verified_readback_with_qualification_snapshot",
            "qualification": "evaluated_snapshot",
            "qualification_status_at_record": verdict["status"],
            "qualification_evidence_ref": gate_ref,
            "qualification_evidence_sha256": gate_sha256,
            "qualification_failures": codes("failures"),
            "qualification_pending": codes("pending"),
            **({"ra_fail_count": verdict["ra_fail_count"]}
               if type(verdict.get("ra_fail_count")) is int else {}),
            "causal_effect_proven": False,
        })
    return output
