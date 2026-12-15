"""Research workflow contract violations shared by validation modules."""

from alpha_research.domain.platform_failures import NETWORK_FAILURE_MESSAGES, SIMULATION_FAILURE_MESSAGES


class ResearchError(RuntimeError):
    pass


class SemanticDecisionRejected(ResearchError):
    """A returned semantic decision failed source validation after bounded repair."""

    def __init__(self, task, reason):
        super().__init__(f"{task}: {reason}")
        self.task = task


class BatchRecoveryRequired(ResearchError):
    """A batch has persisted execution evidence and must not be skipped."""

    def __init__(self, message, *, code=None):
        super().__init__(message)
        self.code = code


class QualificationReadPending(BatchRecoveryRequired):
    """A verified simulation awaits mandatory read-only qualification evidence.

    Created only for a bounded platform query failure before Case mutations.
    It is not an unknown POST and must not reserve another platform slot.
    """

    def __init__(self):
        super().__init__("qualification Alpha details temporarily unavailable",
                         code="NETWORK_READ_UNAVAILABLE")


def network_recovery_code(exc):
    """Read only fixed driver codes, never infer recovery safety from text."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(exc, "recovery_code", None) or getattr(exc, "code", None)
        if isinstance(code, str) and code in NETWORK_FAILURE_MESSAGES:
            return code
        exc = exc.__cause__
    return None


def recovery_failure_code(exc):
    """Safe diagnostics include terminal failures without treating them as outages."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(exc, "recovery_code", None) or getattr(exc, "code", None)
        if isinstance(code, str) and code in (NETWORK_FAILURE_MESSAGES | SIMULATION_FAILURE_MESSAGES):
            return code
        exc = exc.__cause__
    return None
