"""Immutable Optimization source definitions and native research iteration rules."""

from alpha_research.state.fingerprint import fingerprint_json


def expression_code(value):
    """Extract expression text from a platform expression object or a string."""
    return value.get("code") if isinstance(value, dict) else value


def source_properties(details):
    """Return the immutable Alpha definition, excluding changing performance metrics."""
    family = str(details.get("type") or "").upper()
    settings = details.get("settings") if isinstance(details.get("settings"), dict) else {}

    if family == "REGULAR":
        definition = {"regular": expression_code(details.get("regular"))}
    else:
        block = details.get("super") if isinstance(details.get("super"), dict) else {}
        definition = {
            "selection": expression_code(details.get("selection") or block.get("selection")),
            "combo": expression_code(details.get("combo") or block.get("combo")),
        }
    return {"id": details.get("id"), "type": family, "settings": settings, **definition}


def source_properties_digest(details):
    """Stable digest used by Optimization source identity and repository checks."""
    return fingerprint_json(source_properties(details))


def decide_native_iteration(assessment, *, iteration, limit, child, recovery_only):
    """Only a definitive failure or a non-preferred Candidate permits another round."""
    candidate, preferred = assessment.get("candidate_status"), assessment.get("preferred_status")
    retryable = (candidate == "CANDIDATE" and preferred == "NOT_PREFERRED" or
                 candidate in {"METRICS_FAILED", "RA_FAILED", "CORR_REJECTED", "PLATFORM_CHECK_FAILED",
                               "BELOW_THRESHOLD"} and preferred == "NOT_CANDIDATE")
    action = "stop"
    if preferred == "PREFERRED":
        reason = "PREFERRED"
    elif not retryable:
        reason = preferred if candidate == "CANDIDATE" else candidate
    elif recovery_only:
        reason = "RECOVERY_ONLY"
    elif child:
        reason = "CHILD_COMPLETE"
    elif iteration >= limit:
        reason = "ITERATION_LIMIT"
    else:
        action = "continue"
        reason = preferred if candidate == "CANDIDATE" else candidate
    return {"action": action, "reason": reason or "UNKNOWN_REVIEW",
            "candidate_status": candidate, "preferred_status": preferred}
