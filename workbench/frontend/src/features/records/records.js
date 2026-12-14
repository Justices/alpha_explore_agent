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
  if (!fields.name?.trim()) throw new Error('请填写研究名称')
  if (!['regular','super','optimization'].includes(fields.workflow)) throw new Error('工作流无效')
  if (fields.workflow==='optimization' ? !fields.sourceId?.trim() : !fields.region?.trim()) {
    throw new Error('请填写 Region 或来源 Alpha ID')
  }
  return {id:crypto.randomUUID(),name:fields.name.trim(),workflow:fields.workflow,phase:'scope',
    ...(fields.region?.trim()?{region:fields.region.trim().toUpperCase()}:{}),
    ...(fields.workflow==='optimization'?{sourceId:fields.sourceId.trim()}:{}),
    ...(fields.objective?.trim()?{objective:fields.objective.trim()}:{}),
    ...(fields.workflow==='regular'?{ppa:fields.ppa===true}:{}),
    history:[{phase:'scope',at:new Date().toISOString()}]}
}
export function createManualAlpha(fields,cases) {
  if (!cases.some(x=>x.id===fields.caseId)) throw new Error('Alpha 必须关联现有研究任务')
  if (!fields.name?.trim()) throw new Error('请填写 Alpha 名称')
  return {id:crypto.randomUUID(),caseId:fields.caseId,name:fields.name.trim(),metrics:{},
    ...(fields.alphaId?.trim()?{alphaId:fields.alphaId.trim()}:{}),
    ...(fields.expression?.trim()?{expression:fields.expression.trim()}:{}),
    ...(fields.idea?.trim()?{idea:fields.idea.trim()}:{}),
    ...(fields.economics?.trim()?{economics:fields.economics.trim()}:{}),
    raFinal:'pending',auditStatus:'pending',preferredStatus:'pending'}
}
