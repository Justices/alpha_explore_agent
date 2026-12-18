// The server is the sole owner of business validation and admission.
// UI validation prevents obvious omissions; it never grants research eligibility.
const text = (x, name) => {
  if (typeof x !== 'string' || !x.trim() || x.includes('\0')) throw new Error(name + '不可为空')
  return x.trim()
}
const optional = x => typeof x === 'string' && x.trim() ? x.trim() : null
const integer = (x, name, max) => {
  if (x === '' || x === null || x === undefined || !Number.isSafeInteger(Number(x)) ||
      Number(x) < 1 || (max && Number(x) > max)) throw new Error(name + '必须为有效正整数' + (max ? '，不超过 ' + max : ''))
  return Number(x)
}
export function makeResearchRequest(f, datasets = [], kind = 'plan') {
  if (!['plan', 'research'].includes(kind)) throw new Error('操作类型无效')
  const workflow = f.workflow
  if (!['regular', 'super', 'optimization'].includes(workflow)) throw new Error('工作流无效')
  const p = { workflow }
  if (optional(f.task_name)) p.task_name = optional(f.task_name)
  if (workflow === 'regular') {
    p.region = text(f.region, 'Region'); p.delay = 1
    const ids = [...new Set(datasets)]
    if (ids.some(x => typeof x !== 'string' || !/^[A-Za-z0-9_-]+$/.test(x))) throw new Error('Dataset ID 无效')
    if (ids.length) p.dataset_ids = ids
    for (const k of ['category', 'universe']) if (optional(f[k])) p[k] = optional(f[k])
    if (kind === 'research') {
      p.ppa = f.ppa === true; p.continuous = f.continuous === true
      p.simulation_slots = integer(f.simulation_slots, '槽位', 8)
      if (f.max_batches !== '') p.max_batches = integer(f.max_batches, '批次预算')
      if (f.max_simulations !== '') p.max_simulations = integer(f.max_simulations, 'Simulation 预算')
    }
  } else if (workflow === 'super') {
    p.region = text(f.region, 'Region'); p.objective = text(f.objective, '目标')
    if (f.delay !== '') {
      const d = Number(f.delay)
      if (!Number.isSafeInteger(d) || d < 0) throw new Error('Super Delay 无效')
      p.delay = d
    }
    if (kind === 'research') p.max_iterations = integer(f.max_iterations, '迭代轮次', 20)
  } else {
    p.alpha_id = text(f.alpha_id, '来源 Alpha ID')
    if (optional(f.region)) p.region = optional(f.region)
    if (kind === 'research') {
      p.objective = text(f.objective, '优化目标')
      p.max_iterations = integer(f.max_iterations, '迭代轮次', 20)
    } else if (optional(f.objective)) p.objective = optional(f.objective)
  }
  if (kind === 'research') {
    if (workflow === 'regular') p.objective = text(f.objective, '研究目标')
    p.lead = text(f.lead, 'Lead 模型'); p.executor = text(f.executor, 'Executor 模型')
  }
  return p
}

export function isResearchRequestReady(form, datasets = [], kind = 'plan') {
  try { makeResearchRequest(form, datasets, kind); return true }
  catch { return false }
}

export function makeAdoptResearchAction(row, { lead, executor, simulationSlots = 8 } = {}) {
  const id = row?.campaign_id || row?.id
  if (typeof id !== 'string' || !id.trim()) throw new Error('历史 Campaign ID 不可为空')
  if (row?.resumable !== true || row?.contract_compatible === false) throw new Error('该历史 Campaign 未被服务端标记为可接续')
  if (row?.task_id) throw new Error('已有 Task ID 的 Campaign 必须通过原任务恢复')
  if (['queued','running','recovering','execution_unknown'].includes(row?.status)) throw new Error('活动中的 Campaign 不允许创建接续任务')
  return {
    action:'adopt',id:id.trim(),workflow:'regular',
    lead:text(lead,'Lead 模型'),executor:text(executor,'Executor 模型'),
    simulation_slots:integer(simulationSlots,'回测槽位',8)
  }
}

export function makeDeleteResearchAction(row) {
  const id = row?.outcome?.campaign_id || row?.campaign_id || row?.id
  const rawTaskId = row?.task_id
  const taskId = rawTaskId == null || rawTaskId === '' ? null : rawTaskId
  if (typeof id !== 'string' || !id.trim() ||
      (taskId !== null && (typeof taskId !== 'string' || !taskId.trim()))) {
    throw new Error('删除研究记录必须绑定有效 Campaign ID；存在 Task ID 时必须绑定原 Task ID')
  }
  return { action: 'delete', id: id.trim(), task_id: taskId === null ? null : taskId.trim() }
}
