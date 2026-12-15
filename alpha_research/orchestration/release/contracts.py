"""Closed, negative-only shared research release audit vocabulary.

These constants and pure verdict functions cannot authorize live execution.
"""

PROVIDER_HOSTNAMES = frozenset({
    "api.deepseek.com", "open.bigmodel.cn", "api.moonshot.cn",
})
BILLING_STATUSES = frozenset({
    "RELEASE_INVOICE_MATCHED_UNTRUSTED_INPUT", "RELEASE_RECONCILIATION_REQUIRED",
})
BRAIN_STATUSES = frozenset({
    "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE",
    "RELEASE_BRAIN_READ_SCOPE_DENIED",
    "RELEASE_BRAIN_READ_STOP_LATCHED",
    "RELEASE_BRAIN_READ_MONITOR_UNAVAILABLE",
})
CANARY_STATUSES = frozenset({
    "RELEASE_CANARY_STOP_ALREADY_LATCHED",
    "RELEASE_CANARY_STOP_REQUIRED",
    "RELEASE_CANARY_OFFLINE_OBSERVATION_ONLY",
})


def brain_read_status(frames_valid, monitor_state):
    """A denied frame takes priority over the offline monitor verdict."""
    if not frames_valid:
        return "RELEASE_BRAIN_READ_SCOPE_DENIED"
    if monitor_state == "STOPPED":
        return "RELEASE_BRAIN_READ_STOP_LATCHED"
    if monitor_state == "NOT_SUPPLIED":
        return "RELEASE_BRAIN_READ_MONITOR_UNAVAILABLE"
    return "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE"


def canary_status(stop_latched, stop_required):
    """An irreversible Stop always takes priority over local observation."""
    if stop_latched:
        return "RELEASE_CANARY_STOP_ALREADY_LATCHED"
    if stop_required:
        return "RELEASE_CANARY_STOP_REQUIRED"
    return "RELEASE_CANARY_OFFLINE_OBSERVATION_ONLY"
