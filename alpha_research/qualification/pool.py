"""Derived global Alpha pool index; evaluation lineage remains immutable by context.

Duplicate Alpha IDs across Campaigns or Workflow families are consolidated for
pool presentation, never used to bypass live RA / correlation verification.
"""
import hashlib
import json


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        default=str,).encode("utf-8")).hexdigest()


def evidence_hash(details, correlations, failures, pending, *, gate=None,
                  preferred=None):
    """Bind the full two-stage assessment, not only its terminal verdict."""
    return _hash({
        "details": details, "correlations": correlations,
        "failures": sorted(failures), "pending": sorted(pending),
        "gate_evidence": gate or {}, "preferred_evaluation": preferred or {},
    })


def policy_hash(config):
    """Only the admission/selection policy participates, never credentials."""
    return _hash({"candidate": config.get("gate"),
                  "preferred": config.get("preferred")})
