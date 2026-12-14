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
  if(!Array.isArray(body?.items) || !(body.next_cursor===null || (body.next_cursor && typeof body.next_cursor==='object' && !Array.isArray(body.next_cursor) && typeof body.next_cursor.task_id==='string' && typeof body.next_cursor.batch_ref==='string' && (body.next_cursor.proposal_cursor===null || typeof body.next_cursor.proposal_cursor==='string'))))
    throw new Error('反馈待办读取结果格式无效')
  return body
}
export async function feedbackDecision({source,item,decision,reviewNote}) {
  if(!source?.task_id||!source.batch_ref||!item?.sha256||!reviewNote?.trim())throw new Error('反馈来源、提议或复核依据缺失')
  if(!['accept','REJECTED','NEEDS_EVIDENCE'].includes(decision))throw new Error('未知反馈复核操作')
  const action=decision==='accept'?'accept':'disposition'
  return (await postJson('/api/intelligence/feedback',{
    action,task_id:source.task_id,batch_ref:source.batch_ref,sha256:item.sha256,
    ...(action==='disposition'?{decision}:{}),review_note:reviewNote.trim()
  })).body
}
export async function retryFeedbackPublication({source,phase}) {
  if(!source?.task_id || !source.batch_ref || !Object.hasOwn(source.retry||{},phase))throw new Error('没有可以重试的固定阶段')
  return (await postJson('/api/intelligence/feedback',{
    action:'retry',task_id:source.task_id,batch_ref:source.batch_ref,phase
  })).body
}
