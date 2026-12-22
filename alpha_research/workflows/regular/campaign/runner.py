from alpha_research.observability import get_logger

from alpha_research.agents.model_contracts import ModelError

from alpha_research.domain.platform_failures import (
    NETWORK_FAILURE_MESSAGES,
    SIMULATION_FAILURE_MESSAGES,
)

from alpha_research.agents.governance import ModelBudgetError

from alpha_research.workflows.regular.errors import (
    BatchRecoveryRequired, FieldPacketModelError, SemanticDecisionRejected,
    network_recovery_code, recovery_failure_code,
)

logger = get_logger(__name__)

def _interruption_reason(exc, *, generation_pending, evidence_present):
    if isinstance(exc, FieldPacketModelError):
        reason = f"{exc.summary}；请核对原批次模型记录"
    elif isinstance(exc, (ModelError, ModelBudgetError)):
        reason = (
            "模型调用或记录核验异常，表达式生成中断；已保存原批次，恢复前核对模型记录和回测回执"
            if generation_pending else "模型调用或记录核验异常；恢复前核对原批次模型记录"
        )
    elif isinstance(exc, SemanticDecisionRejected):
        reason = f"字段语义证据校验失败（{exc}）；已保留原字段包和原批次"
    else:
        if (generation_pending and not evidence_present and not isinstance(exc, BatchRecoveryRequired)
                and network_recovery_code(exc) is None):
            return "表达式生成未完成；已保存原批次，请核对生成记录后恢复"
        return (NETWORK_FAILURE_MESSAGES | SIMULATION_FAILURE_MESSAGES).get(
            recovery_failure_code(exc), "回测批次存在未核实的执行记录；请核对原始回执后恢复")
    if evidence_present:
        reason += "；存在回测执行证据，须按原意图核验"
    return reason
