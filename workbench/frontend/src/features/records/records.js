// Conservative offline merge. The Python persistence module remains the schema authority.
export const emptyRecords=()=>({version:1,cases:[],alphas:[]})
export function assertEnvelope(value) {
  if (value?.version!==1 || !Array.isArray(value.cases) || !Array.isArray(value.alphas)) {
    throw new Error('工作台 JSON 须为 v1，包含 cases 和 alphas')
  }
  return value
}
function mergeById(existing,incoming,label) {
  const result=new Map()
  for (const item of existing) {
    if (!item || typeof item.id!=='string' || !item.id.trim() || result.has(item.id)) throw new Error(label+'原记录异常')
    result.set(item.id,item)
  }
  const seen=new Set()
  for (const item of incoming) {
    if (!item || typeof item.id!=='string' || !item.id.trim() || seen.has(item.id)) throw new Error(label+'导入记录 ID 缺失或重复')
    seen.add(item.id)
    if (result.has(item.id) && JSON.stringify(result.get(item.id))!==JSON.stringify(item)) {
      throw new Error(label+'存在同 ID 的不同版本；已停止导入，不覆盖本地数据')
    }
    result.set(item.id,item)
  }
  return [...result.values()]
}
export function mergeRecords(local, incoming) {
  assertEnvelope(local); assertEnvelope(incoming)
  return {version:1,
    cases:mergeById(local.cases,incoming.cases,'研究任务'),
    alphas:mergeById(local.alphas,incoming.alphas,'Alpha')}
}
export function createManualCase(fields) {
  const name=optionalCaseText(fields.name,'任务名称')
  if(!name)throw new Error('请填写研究名称')
  if(!['regular','super','optimization'].includes(fields.workflow))throw new Error('工作流无效')
  const region=optionalCaseText(fields.region,'Region')
  const sourceId=optionalCaseText(fields.sourceId,'来源 Alpha ID')
  if(fields.workflow==='optimization'?!sourceId:!region)
    throw new Error('请填写所需的 Region 或来源 Alpha ID')
  const delay=fields.workflow==='regular'?1:
    fields.workflow==='super'&&fields.delay!==''&&fields.delay!=null?Number(fields.delay):null
  if(delay!==null&&(!Number.isSafeInteger(delay)||delay<0))
    throw new Error('Delay 必须是非负整数')
  const sourceType=optionalCaseText(fields.sourceType,'来源类型')
  if(sourceType&& !['regular','super'].includes(sourceType))throw new Error('来源类型必须是 Regular 或 Super')
  const row={id:crypto.randomUUID(),name,workflow:fields.workflow,phase:'scope',
    ...(region?{region:region.toUpperCase()}:{}),
    ...(optionalCaseText(fields.dataset,'Dataset')?{dataset:optionalCaseText(fields.dataset,'Dataset')}:{}),
    ...(optionalCaseText(fields.category,'Category')?{category:optionalCaseText(fields.category,'Category')}:{}),
    ...(optionalCaseText(fields.universe,'Universe')?{universe:optionalCaseText(fields.universe,'Universe')}:{}),
    ...(delay!==null?{delay}:{}),
    ...(fields.workflow==='optimization'?{sourceId,...(sourceType?{sourceType}:{}),
      ...(optionalCaseText(fields.sourceSnapshot,'来源快照')?{sourceSnapshot:optionalCaseText(fields.sourceSnapshot,'来源快照')}:{} )}:{}),
    ...(optionalCaseText(fields.objective,'研究目标')?{objective:optionalCaseText(fields.objective,'研究目标')}:{}),
    ...(optionalCaseText(fields.constraints,'额外硬约束')?{constraints:optionalCaseText(fields.constraints,'额外硬约束')}:{}),
    ...(optionalCaseText(fields.scopeEvidence,'范围证据')?{scopeEvidence:optionalCaseText(fields.scopeEvidence,'范围证据')}:{}),
    ...(optionalCaseText(fields.coverage,'范围覆盖')?{coverage:optionalCaseText(fields.coverage,'范围覆盖')}:{}),
    ...(optionalCaseText(fields.budget,'预算')?{budget:optionalCaseText(fields.budget,'预算')}:{}),
    ...(fields.workflow==='regular'?{ppa:fields.ppa===true}:{}),
    history:[{phase:'scope',at:new Date().toISOString()}]}
  return row
}
export function createManualAlpha(fields,cases) {
  const caseRecord=cases.find(x=>x.id===fields.caseId)
  if(!caseRecord)throw new Error('Alpha 必须关联现有研究任务')
  const name=optionalCaseText(fields.name,'Alpha 名称')
  if(!name)throw new Error('请填写 Alpha 名称')
  const row={id:crypto.randomUUID(),caseId:fields.caseId,name,metrics:{},
    raFinal:'pending',auditStatus:'pending',preferredStatus:'pending'}
  for(const key of ['alphaId','expression','fields','operators','idea','dataReason','operatorReason',
    'economics','settings','receipt','units']){
    const value=optionalCaseText(fields[key],key)
    if(value)row[key]=value
  }
  if(caseRecord.workflow==='regular'){
    const dataset=optionalCaseText(fields.dataset,'Dataset')
    if(dataset&&caseRecord.dataset){
      const allowed=caseRecord.dataset.replace(/，/g,',').replace(/\n/g,',').split(',').map(x=>x.trim()).filter(Boolean)
      if(!allowed.includes(dataset))throw new Error('Alpha Dataset 超出研究任务硬约束')
    }
    if(dataset)row.dataset=dataset
    for(const key of ['category','universe']){
      const value=optionalCaseText(fields[key],key)
      if(value&&caseRecord[key]!=null&&caseRecord[key]!==value)throw new Error('Alpha '+key+' 与研究任务硬约束冲突')
      if(value)row[key]=value
    }
    if(fields.delay!==''&&fields.delay!=null){
      const delay=Number(fields.delay)
      if(!Number.isSafeInteger(delay)||delay<0)throw new Error('Alpha Delay 必须是非负整数')
      if(caseRecord.delay!=null&&caseRecord.delay!==delay)throw new Error('Alpha Delay 与研究任务硬约束冲突')
      row.delay=delay
    }
    if(caseRecord.ppa&&fields.operatorCount!==''&&fields.operatorCount!=null){
      const count=Number(fields.operatorCount)
      if(!Number.isSafeInteger(count)||count<0)throw new Error('PPA 操作符调用次数必须是非负整数')
      row.operatorCount=count
    }
  }
  return row
}

const METRIC_KEYS = ['sharpe','fitness','turnover','drawdown','coverage','robustness','costs','local','prod','self','pairwise','weight']
const CORRELATION_METRICS = ['local','prod','self','pairwise']
const ALL_EVIDENCE = ['raCount','raFinal','raRef','localRef','localComplete','corrRef','pairwise','pairRef','auditStatus','auditRef','preferredStatus','preferredRef','subUniverse']
const changed = (a,b,keys) => keys.some(k => JSON.stringify(a?.[k] ?? null) !== JSON.stringify(b?.[k] ?? null))
const changedMetric = (a,b,keys) => keys.some(k => JSON.stringify(a?.metrics?.[k] ?? null) !== JSON.stringify(b?.metrics?.[k] ?? null))
function clearEvidence(record, metricKeys, fields) {
  const metrics = {...(record.metrics || {})}
  metricKeys.forEach(k => delete metrics[k])
  record.metrics = metrics
  fields.forEach(k => { record[k] = null })
}

// Mirrors the legacy editor's evidence dependency graph. This function only
// invalidates downstream evidence; it never calculates or promotes an audit result.
export function invalidateAlphaEvidence(original, next, force = false) {
  if (!original?.id) return next
  const performanceMetrics = METRIC_KEYS.filter(k => !CORRELATION_METRICS.includes(k))
  if (force) {
    clearEvidence(next, METRIC_KEYS, ALL_EVIDENCE)
    next.alphaId = null; next.settings = null; next.receipt = null
    return next
  }
  const definitionChanged = changed(original,next,['expression','fields','operators','settings','dataset','category','delay','universe','operatorCount','units'])
  const alphaIdChanged = changed(original,next,['alphaId'])
  const receiptChanged = changed(original,next,['receipt'])
  const performanceChanged = changedMetric(original,next,performanceMetrics)
  if (definitionChanged) {
    clearEvidence(next,METRIC_KEYS,ALL_EVIDENCE)
    if (!alphaIdChanged) next.alphaId = null
    if (!receiptChanged) next.receipt = null
    return next
  }
  if (performanceChanged || receiptChanged || alphaIdChanged) {
    const downstreamOfRa = ALL_EVIDENCE.filter(key => !['raCount','raFinal','raRef'].includes(key))
    clearEvidence(next,CORRELATION_METRICS,downstreamOfRa)
    if ((performanceChanged || alphaIdChanged) && !receiptChanged) next.receipt = null
    return next
  }
  if (changed(original,next,['raCount','raFinal','raRef'])) {
    clearEvidence(next,CORRELATION_METRICS,['localRef','localComplete','corrRef','pairwise','pairRef','auditStatus','auditRef','preferredStatus','preferredRef','subUniverse'])
    return next
  }
  const policyChanged = changed(original,next,['corrLimit','policyRef'])
  const localMetricChanged = changedMetric(original,next,['local'])
  const localEvidenceChanged = changed(original,next,['localRef','localComplete'])
  if (policyChanged || localMetricChanged || localEvidenceChanged) {
    clearEvidence(next,['prod','self','pairwise'],['corrRef','pairwise','pairRef','auditStatus','auditRef','preferredStatus','preferredRef','subUniverse'])
    if ((policyChanged || localMetricChanged) && !changed(original,next,['localRef'])) next.localRef = null
    if ((policyChanged || localMetricChanged || changed(original,next,['localRef'])) && !changed(original,next,['localComplete'])) next.localComplete = null
    return next
  }
  const platformChanged = changedMetric(original,next,['prod','self']) || changed(original,next,['corrRef'])
  if (platformChanged) {
    clearEvidence(next,['pairwise'],['pairwise','pairRef','auditStatus','auditRef','preferredStatus','preferredRef','subUniverse'])
    if (changedMetric(original,next,['prod','self']) && !changed(original,next,['corrRef'])) next.corrRef = null
    return next
  }
  const pairwiseChanged = changedMetric(original,next,['pairwise']) || changed(original,next,['pairwise','pairRef'])
  if (pairwiseChanged) {
    clearEvidence(next,[],['auditStatus','auditRef','preferredStatus','preferredRef','subUniverse'])
    if (changedMetric(original,next,['pairwise']) && !changed(original,next,['pairRef'])) next.pairRef = null
    return next
  }
  if (changed(original,next,['auditStatus','auditRef'])) {
    clearEvidence(next,[],['preferredStatus','preferredRef','subUniverse'])
    return next
  }
  if (changed(original,next,['subUniverse'])) {
    clearEvidence(next,[],['preferredStatus','preferredRef'])
    return next
  }
  if (changed(original,next,['preferredStatus']) && !changed(original,next,['preferredRef'])) next.preferredRef = null
  return next
}


const CASE_PHASES = ['scope','hypothesis','simulation','review','closed']
const CASE_TEXT_FIELDS = ['scopeEvidence','coverage','budget']
function optionalCaseText(value,key) {
  if (value == null) return null
  if (typeof value !== 'string' || value.includes('\0')) throw new Error(key+' 必须是文本')
  return value.trim() || null
}

// Preserve the original workflow and all creation-time hard constraints.
// Only the fields exposed by the legacy editor are mutable here.
export function updateManualCase(original, fields, at = new Date().toISOString()) {
  if (!original?.id || !['regular','super','optimization'].includes(original.workflow)) {
    throw new Error('只能编辑已存在的有效手工研究任务')
  }
  const name = optionalCaseText(fields.name,'任务名称')
  if (!name) throw new Error('请填写研究名称')
  if (!CASE_PHASES.includes(fields.phase)) throw new Error('研究阶段无效')
  if (typeof at !== 'string' || !Number.isFinite(Date.parse(at))) throw new Error('阶段历史时间无效')

  const next = {...original,name,phase:fields.phase}
  if (original.region) {
    next.region = original.region
  } else {
    const region = optionalCaseText(fields.region,'Region')
    if (region) next.region = region.toUpperCase()
    else if (original.workflow !== 'optimization') throw new Error('请填写所需的区域')
    else next.region = null
  }

  // The legacy editor locks an existing non-empty objective and all constraints.
  next.objective = original.objective?.trim()
    ? original.objective
    : optionalCaseText(fields.objective,'研究目标')
  next.constraints = original.constraints ?? null

  for (const key of CASE_TEXT_FIELDS) next[key] = optionalCaseText(fields[key],key)
  if (original.workflow === 'optimization') {
    const sourceType = optionalCaseText(fields.sourceType,'来源类型')
    if (sourceType && !['regular','super'].includes(sourceType)) throw new Error('来源类型必须是 Regular 或 Super')
    next.sourceType = sourceType
    next.sourceSnapshot = optionalCaseText(fields.sourceSnapshot,'来源快照')
  }

  const history = Array.isArray(original.history) ? original.history : []
  next.history = original.phase === next.phase
    ? history
    : [...history,{phase:next.phase,at}]
  return next
}

export function caseSourceChanged(original, next) {
  return changed(original,next,['sourceType','sourceSnapshot','region'])
}
