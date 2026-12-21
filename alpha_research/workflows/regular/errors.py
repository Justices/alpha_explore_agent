"""Research workflow contract violations shared by validation modules."""

from alpha_research.agents.model_contracts import ModelError
from alpha_research.errors import BatchRecoveryRequired, ResearchError
from alpha_research.domain.platform_failures import network_recovery_code, recovery_failure_code

__all__ = ["BatchRecoveryRequired", "ResearchError", "QualificationReadPending",
           "SemanticDecisionRejected", "FieldPacketModelError", "network_recovery_code", "recovery_failure_code"]


class FieldPacketModelError(ModelError):
    """The first gap in the ordered checkpoint, with its observed sibling failures."""

    def __init__(self, failures, total):
        first = min(failures)
        cause = failures[first]
        packets = "、".join(str(i + 1) for i in sorted(failures))
        message = (f"字段语义分析中断，已保存 {first}/{total} 包；"
                   f"第 {packets} 包模型调用或核验失败")
        detail = cause.safe_detail()
        if detail:
            prefix = f"第 {first + 1} 包 · " if len(failures) > 1 else ""
            message += f"；{prefix}{detail}"
        self.summary = message
        # Programmatic callers still receive the original diagnostic (e.g.
        # a changed route). Only the separate summary is safe for progress.
        super().__init__(str(cause), receipt=cause.receipt, reason=cause.reason,
                         exit_code=cause.exit_code, call_id=cause.call_id)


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
