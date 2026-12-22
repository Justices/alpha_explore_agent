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


def _latest(candidate_rows, preferred_by_id):
    # Prefer the latest *assessment*, not the latest success: stale PASS
    # must not survive a newer failed or unresolved re-assessment.
    newest = sorted(candidate_rows,
                    key=lambda row: (row["updated_at"], row["candidate_id"]))[-1]
    preferred = preferred_by_id.get(newest["candidate_id"])
    sha = newest.get("evidence_sha256")
    policy = newest.get("policy_sha256")
    same_identity = bool(preferred and
                         preferred.get("candidate_id") == newest.get("candidate_id") and
                         preferred.get("alpha_id") == newest.get("alpha_id") and
                         preferred.get("workflow") == newest.get("workflow") and
                         preferred.get("source_ref") == newest.get("source_ref") and
                         preferred.get("candidate_ref") == newest.get("candidate_ref"))
    same_evidence = bool(same_identity and
                         isinstance(sha, str) and len(sha) == 64 and
                         isinstance(policy, str) and len(policy) == 64 and
                         preferred.get("evidence_sha256") == sha and
                         preferred.get("policy_sha256") == policy)
    if same_evidence:
        preferred_status = preferred["status"]
    elif newest.get("status") in {"CANDIDATE", "EVALUATION_PENDING"}:
        preferred_status = "PENDING_PREFERRED"
    else:
        preferred_status = "NOT_CANDIDATE"
    return newest, preferred_status
