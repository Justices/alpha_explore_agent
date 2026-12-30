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
      if (!p.continuous && f.optimize_selected === true) p.optimize_selected = true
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
    if (f.goal_enabled) {
      if (!['CANDIDATE', 'PREFERRED'].includes(f.goal_qualification)) throw new Error('请选择目标资格')
      const goal = { qualification: f.goal_qualification, count: integer(f.goal_count, '目标数量') }
      if (String(f.goal_margin ?? '').trim()) {
        const value = Number(f.goal_margin)
        if (!Number.isFinite(value)) throw new Error('Margin 门槛必须为有限数值')
        goal.margin_gt_bp = value
      }
      if (p.optimize_selected && f.goal_include_children) goal.include_optimizations = true
      p.goal_criteria = goal
    }
    if (workflow === 'regular') p.objective = text(f.objective, '研究目标')
    p.lead = text(f.lead, 'Lead 模型'); p.executor = text(f.executor, 'Executor 模型')
  }
  return p
}

export function isResearchRequestReady(form, datasets = [], kind = 'plan') {
  try { makeResearchRequest(form, datasets, kind); return true }
  catch { return false }
}
