"""Research workflow contract violations shared by validation modules."""

from alpha_research.errors import BatchRecoveryRequired, ResearchError
from alpha_research.domain.platform_failures import network_recovery_code, recovery_failure_code

__all__ = ["BatchRecoveryRequired", "ResearchError", "QualificationReadPending",
           "SemanticDecisionRejected", "network_recovery_code", "recovery_failure_code"]


class SemanticDecisionRejected(ResearchError):
    """A returned semantic decision failed source validation after bounded repair."""

    def __init__(self, task, reason):
        super().__init__(f"{task}: {reason}")
        self.task = task


class QualificationReadPending(BatchRecoveryRequired):
    """A verified simulation awaits mandatory read-only qualification evidence.

    Created only for a bounded platform query failure before Case mutations.
    It is not an unknown POST and must not reserve another platform slot.
    """

    def __init__(self):
        super().__init__("qualification Alpha details temporarily unavailable",
                         code="NETWORK_READ_UNAVAILABLE")
