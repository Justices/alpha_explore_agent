// task_model_totals returns per-task counts and sums of recorded token usage.
const fields = [
  ['calls', '模型调用'],
  ['in_flight', '调用中'],
  ['unknown', '结果待核对'],
  ['failed', '调用失败'],
  ['reported_input', '已报告输入 Token'],
  ['reported_output', '已报告输出 Token'],
  ['incomplete_usage', '用量不完整']
]

export function telemetrySummary(row) {
  const usage = row.model_usage
  if (!usage) return []
  return fields.flatMap(([key,label]) => {
    const value = usage[key]
    return Number.isSafeInteger(value) && value >= 0 ? [[label, value]] : []
  })
}
