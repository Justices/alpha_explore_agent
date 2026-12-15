export function taskGroups(status) {
  return [
    { name: 'Regular Campaign', items: status?.campaigns, key: 'campaign_id' },
    { name: 'Super', items: status?.super_runs, key: 'run_id' },
    { name: '指定 Alpha 优化', items: status?.candidate_branches, key: 'branch_id' }
  ].map((group) => ({
    name: group.name,
    rows: Array.isArray(group.items) ? group.items.map((item) => ({
      id: item[group.key] || item.id || '—',
      status: item.status || item.candidate_status || '未知',
      resumable: item.resumable === true,
      error: item.error || item.failure_reason || '',
      workflow: item.workflow || group.name,
      compatible: item.contract_compatible !== false
    })) : []
  }))
}
