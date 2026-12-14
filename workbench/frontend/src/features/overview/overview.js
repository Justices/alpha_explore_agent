export function overviewCounts(records, status) {
  const pool = status?.global_alpha_pool
  const available = pool?.status === 'available'
  // Missing evidence is UNKNOWN, never zero or an eligibility decision.
  return [
    { label: '手工研究任务', value: records ? (records.case_count ?? records.cases?.length ?? '—') : '—' },
    { label: '手工 Alpha 记录', value: records ? (records.alpha_count ?? records.alphas?.length ?? '—') : '—' },
    { label: 'Agent Candidate（平台证据）', value: available && Number.isInteger(pool.candidate_count) ? pool.candidate_count : '—' },
    { label: 'Agent Preferred（平台证据）', value: available && Number.isInteger(pool.preferred_count) ? pool.preferred_count : '—' }
  ]
}

export function summaryRows(status) {
  return [
    { name: 'Regular', items: status?.campaigns },
    { name: 'Super', items: status?.super_runs },
    { name: '指定 Alpha 优化', items: status?.candidate_branches },
    { name: '优化来源', items: status?.optimization_sources },
    { name: '优化运行', items: status?.optimization_runs },
    { name: '审核记录', items: status?.candidate_evaluations }
  ].flatMap(({ name, items }) => Array.isArray(items) ? items.map((item) => ({
    kind: name,
    id: item.campaign_id || item.branch_id || item.run_id || item.alpha_id || item.id || '—',
    status: item.candidate_status || item.status || '未知'
  })) : [])
}
