// Display only fields recorded by the service. No qualification or recovery decisions here.
const workflows = {
  regular:'Regular 研究', super:'Super 研究', optimization:'Alpha 优化',
  data_cognition:'数据认知', research_cognition:'研究认知',
  regular_plan:'Regular 预检', super_plan:'Super 预检', optimization_plan:'优化预检'
}
const states = {
  ACTIVE:'调度中', NO_PROPOSALS:'无发布提案', DRAINING:'收尾中', STARTING:'启动中',
  QUEUED:'排队中', RUNNING:'运行中', RECOVERING:'恢复中', EXECUTION_UNKNOWN:'执行状态待核对',
  EXITED:'执行已结束', ISOLATED:'执行已隔离', IDLE:'暂无启动记录', CANCELLED:'已取消', CANCELED:'已取消', STOPPED:'已停止',
  PREPARED:'准备就绪', POSTING:'提交中', SUBMITTED:'已提交回测', RESPONSE_RECEIVED:'已收到响应',
  OUTCOME_UNKNOWN:'提交结果待核对', READ_BACK:'已读回', UNRESOLVED:'结果待核对',
  PENDING:'待核验', FAILED:'失败', ERROR:'出错', BLOCKED:'受阻', PAUSED:'已暂停',
  PARTIAL:'部分完成', COMPLETE:'已完成', COMPLETED:'已完成', SUCCESS:'成功',
  FIELD_PRESTUDY_COMPLETE:'字段预研任务完成', BUDGET_LIMITED:'预算受限', BUDGET_EXHAUSTED:'预算已用尽',
  CONFLICT:'存在冲突', UNREADABLE:'无法读取', OWNERSHIP_AMBIGUOUS:'归属不明确',
  DELETED:'已受理，已删除', ADMITTED:'已受理', UNKNOWN:'未知',
  IN_FLIGHT:'处理中', SUBMITTING:'发送中',
  TERMINAL_FAILURE:'回测失败', PROVEN_UNSENT:'确认未发送', EVALUATION_PENDING:'待审核',
  CURRENT:'有效', EXPIRED:'已过期', MISSING:'缺少画像', STALE:'定义已变化',
  RECHECK:'需复核', PROPOSED:'已生成', REUSED:'已复用', READY:'就绪'
}

export function workflowLabel(row) {
  if (row.task_kind === 'prestudy') return '字段预研'
  return Object.hasOwn(workflows,row.workflow) ? workflows[row.workflow] : row.workflow || '类型未知'
}
export function statusLabel(value) {
  if (typeof value !== 'string' || !value.trim()) return '未知'
  const key=value.toUpperCase()
  return Object.hasOwn(states,key) ? states[key] : value
}
// The intent stays POSTING after the platform has acknowledged the attempt.
// A recorded Location is that acknowledgment, never a result or permission to retry.
export function simulationStatusLabel({status, location}) {
  if (status === 'POSTING' && typeof location === 'string' && location.trim()) return '已提交待读回'
  return statusLabel(status)
}
export function scopeLabel(scope = {}) {
  const delay = scope?.delay
  return [scope?.region, delay != null && delay !== '' ? 'D'+delay : '', scope?.universe]
    .filter(Boolean).join(' / ') || '范围未记录'
}
const localDate = new Intl.DateTimeFormat('zh-CN',{
  year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'
})
export function localTime(value) {
  if (!value || !Number.isFinite(Date.parse(value))) return '时间未知'
  return localDate.format(new Date(value))
}
