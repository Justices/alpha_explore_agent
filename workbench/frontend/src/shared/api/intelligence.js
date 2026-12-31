import { getJson, postJson } from './http.js'

// Consumer-owned narrow ports. The existing Python application owns all
// identity, source evidence, pagination, and publication decisions.
function params(scope,dataset) {
  if (!scope?.region || !['0','1'].includes(String(scope.delay)) || !scope.universe ||
      !dataset) throw new Error('请选择完整研究范围和 Dataset')
  return new URLSearchParams({region:scope.region,delay:String(scope.delay),universe:scope.universe,dataset_id:dataset})
}
function assertScan(body) {
  if (!Array.isArray(body?.items) || (body.next_cursor!==null && typeof body.next_cursor!=='string') ||
      !Number.isInteger(body.scanned) || !Number.isInteger(body.unavailable_records)) {
    throw new Error('研究知识扫描响应格式无效')
  }
  return body
}
export async function publishedDirections(scope,dataset,after=null,{signal}={}) {
  const q=params(scope,dataset)
  q.set('limit','25');if(after)q.set('after',after)
  return assertScan((await getJson('/api/research-intelligence/directions?'+q,{signal})).body)
}
export async function publishedAssets(scope,dataset,kind,after=null,{signal}={}) {
  if(!['research_method','signal_pattern'].includes(kind))throw new Error('无效的知识资产类别')
  const q=params(scope,dataset)
  q.set('kind',kind);q.set('limit','25');if(after)q.set('after',after)
  return assertScan((await getJson('/api/research-intelligence/assets?'+q,{signal})).body)
}
export async function knowledgeHistory(scope,dataset,{directionId='',view='versions',offset=0,signal}={}) {
  if(!['versions','conflicts'].includes(view) || !Number.isSafeInteger(offset) || offset<0)
    throw new Error('知识历史分页参数无效')
  const q=params(scope,dataset)
  q.set('view',view);q.set('offset',String(offset));q.set('limit','25')
  if(directionId)q.set('direction_id',directionId)
  const {body}=await getJson('/api/intelligence/history?'+q,{signal})
  if(!Array.isArray(body?.items)||!(body.next_offset===null||Number.isInteger(body.next_offset)))
    throw new Error('知识历史记录格式无效')
  return body
}
export async function feedbackInbox(cursor=null) {
  const {body}=await postJson('/api/intelligence/feedback',{action:'inbox',cursor,limit:10})
  const next=body?.next_cursor
  if(!Array.isArray(body?.items)||body.items.some(source=>!validFeedbackSource(source)||
      !Array.isArray(source.items)||!source.items.length||source.items.some(item=>
        !item?.sha256||!item.proposal||!item.publication?.status))||
     (next!==null&&(!['regular','native'].includes(next?.source)||!next.task_id||!next.batch_ref||
      typeof next.proposal_cursor!=='string'||!next.proposal_cursor)))
    throw new Error('反馈待办读取结果格式无效')
  return body
}
function validFeedbackSource(source){
  return source?.task_id&&source.batch_ref&&
    (source.source==='regular'&&!source.result_id||source.source==='native'&&Boolean(source.result_id))
}
export async function feedbackDecision({source,item,decision,reviewNote}) {
  if(!validFeedbackSource(source)||!item?.sha256||!reviewNote?.trim())throw new Error('反馈来源、提议或复核依据缺失')
  if(!['accept','publish','REJECTED','NEEDS_EVIDENCE'].includes(decision))throw new Error('未知反馈复核操作')
  if(decision==='publish' && (source.source!=='regular' || item.publication?.can_publish!==true))
    throw new Error('此反馈当前不可发布')
  const action=['accept','publish'].includes(decision)?decision:'disposition'
  return (await postJson('/api/intelligence/feedback',{
    action,source:source.source,task_id:source.task_id,batch_ref:source.batch_ref,sha256:item.sha256,
    ...(source.result_id ? {result_id:source.result_id} : {}),
    ...(action==='disposition'?{decision}:{}),review_note:reviewNote.trim()
  })).body
}
export function buildCognitionRequest({
  scope,target,workflow,maximum,lead,executor,allowModelCall,
  operationId,expected=null,includeFieldSemantics=false,includeDatasetSemantics=false,
  includeSignalPatterns=false
}) {
  const delay=Number(scope?.delay)
  if(!scope?.region||!['0','1'].includes(String(scope.delay))||!scope?.universe)
    throw new Error('认知任务必须选择完整有效的平台范围')
  if(!['data_cognition','research_cognition'].includes(workflow))
    throw new Error('认知任务类型无效')
  if(!Number.isSafeInteger(maximum)||maximum<1||maximum>100)
    throw new Error('语义样本上限必须为 1–100')
  if(typeof lead!=='string'||!lead.trim()||typeof executor!=='string'||!executor.trim())
    throw new Error('必须明确选择 Lead 和 Executor 模型')
  if(allowModelCall!==true)throw new Error('必须明确授权本次模型调用')
  if(typeof operationId!=='string'||!/^[0-9a-f]{32}$/.test(operationId))
    throw new Error('认知任务操作标识无效')
  const targetKeys=Object.keys(target||{}).filter(key=>target[key]!==undefined&&target[key]!==null&&target[key]!=='')
  if(targetKeys.length!==1||!['dataset_id','category_id'].includes(targetKeys[0]))
    throw new Error('认知任务必须指定唯一 Dataset 或 Category')
  const targetKey=targetKeys[0],targetId=target[targetKey]
  if(typeof targetId!=='string'||!/^[A-Za-z0-9_-]{1,120}$/.test(targetId))
    throw new Error('认知任务目标标识无效')
  if(workflow==='research_cognition'&&targetKey!=='dataset_id')
    throw new Error('研究认知必须以 Dataset 为目标')
  if(typeof includeFieldSemantics!=='boolean'||(includeFieldSemantics&&(workflow!=='data_cognition'||targetKey!=='dataset_id')))
    throw new Error('逐字段语义仅适用于 Dataset 数据认知')
  if(typeof includeDatasetSemantics!=='boolean'||(includeDatasetSemantics&&(workflow!=='data_cognition'||targetKey!=='dataset_id')))
    throw new Error('独立 Dataset 语义仅适用于 Dataset 数据认知')
  if(typeof includeSignalPatterns!=='boolean'||(includeSignalPatterns&&workflow!=='research_cognition'))
    throw new Error('信号模式建议仅适用于研究认知')
  if(expected!==null&&(workflow!=='data_cognition'||typeof expected!=='string'||!/^[0-9a-f]{64}$/.test(expected)))
    throw new Error('知识版本摘要仅适用于数据认知，且必须是有效 SHA-256')
  const request={workflow,region:scope.region,delay,universe:scope.universe,
    [targetKey]:targetId,maximum,lead:lead.trim(),executor:executor.trim(),
    allow_model_call:true,operation_id:operationId}
  if(expected)request.expected=expected
  if(workflow==='data_cognition'&&targetKey==='dataset_id')request.include_field_semantics=includeFieldSemantics
  if(workflow==='data_cognition'&&targetKey==='dataset_id')request.include_dataset_semantics=includeDatasetSemantics
  if(workflow==='research_cognition')request.include_signal_patterns=includeSignalPatterns
  return request
}

export async function startCognitionTask(request) {
  const {body}=await postJson('/api/intelligence/tasks',request)
  if(!body||typeof body.task_id!=='string'||!body.task_id)
    throw new Error('认知任务响应缺少 task_id；请先核对任务列表')
  return body
}

export async function cognitionModels({signal}={}) {
  const {body}=await getJson('/api/models',{signal})
  if(!Array.isArray(body?.entries)||body.entries.some(row=>!row||typeof row.id!=='string'))
    throw new Error('模型注册中心格式无效')
  return body.entries
}
