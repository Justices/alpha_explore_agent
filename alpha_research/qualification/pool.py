"""Derived global Alpha pool index; evaluation lineage remains immutable by context.

Duplicate Alpha IDs across Campaigns or Workflow families are consolidated for
pool presentation, never used to bypass live RA / correlation verification.
"""
from alpha_research.qualification.applicability import APPROVED_RULES
from alpha_research.state.fingerprint import canonical_json_text, fingerprint_json


def _hash(value):
    return fingerprint_json(value)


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


def workflow_policy(config, workflow):
    return _hash({"criteria": policy_hash(config), "workflow": workflow,
                  "gate_version": 2, "evidence_version": 2,
                  "local_prefilter": 1 if workflow == "regular" else None,
                  "ra_rules": [[list(k), v] for k, v in sorted(APPROVED_RULES.items()) if k[0] == workflow]})


def policy_selection(config):
    return canonical_json_text({k: workflow_policy(config, k) for k in ("regular", "super", "optimization")})
