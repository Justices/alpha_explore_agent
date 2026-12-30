import { getJson, postJson } from './http.js'
import { validatePage } from './pagination.js'
import { catalogSettings } from './catalog.js'
export async function listModels() {
  const { body } = await getJson('/api/models')
  if (!Array.isArray(body?.entries)) throw new Error('模型注册中心格式无效')
  return body.entries
}
export const platformSettings = (refresh = false) => catalogSettings({refresh})
export async function readSlots() { return (await getJson('/api/slots')).body }
export async function readTaskPage({page=1,pageSize=20,q='',direction='desc',kind='all',pageVersion,signal}={}){
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction,kind,view:'summary'})
  if(pageVersion)params.set('page_version',pageVersion)
  const {body}=await getJson('/api/tasks?'+params,{signal})
  return validatePage(body,pageSize)
}
async function readResearchHistory(path,{page=1,pageSize=20,q='',direction='desc',taskId,owner='all',pageVersion,signal}={}){
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction,owner})
  if(taskId)params.set('task_id',taskId)
  if(pageVersion)params.set('page_version',pageVersion)
  const {body}=await getJson(path+'?'+params,{signal})
  return validatePage(body,pageSize)
}
export const readCampaignPage = options => readResearchHistory('/api/campaigns', options)
export const readRuntimePage = options => readResearchHistory('/api/runtime-history', options)
export async function readCampaignDetail(id, taskId, {view='subtasks',page=1,pageSize=20,q='',direction='asc',pageVersion,signal}={}) {
  const {body}=await getJson('/api/campaign-detail?'+new URLSearchParams({
    id,task_id:taskId||'',view,page:String(page),page_size:String(pageSize),q,direction,
    ...(pageVersion?{page_version:pageVersion}:{})
  }),{signal})
  if(body?.campaign_id!==id||body?.view!==view||(taskId&&body.task_id!==taskId))throw new Error('Campaign 详情身份契约不匹配')
  validatePage(body,pageSize)
  return body
}
function collectionParams(name, options={}) {
  const {page,pageSize,pageVersion}=options
  return {...(page ? {[name+'_page']:String(page)} : {}),
    ...(pageSize ? {[name+'_page_size']:String(pageSize)} : {}),
    ...(pageVersion ? {[name+'_page_version']:pageVersion} : {})}
}
export async function readSummary(id, taskId, {page=1,pageSize=20,q='',direction='desc',pageVersion,reviews,signal}={}) {
  const {body}=await getJson('/api/research-summary?'+new URLSearchParams({
    id,task_id:taskId||'',page:String(page),page_size:String(pageSize),q,direction,
    ...collectionParams('research_attempts',{pageVersion}),...collectionParams('dataset_reviews',reviews)
  }),{signal})
  if(body?.campaign_id!==id || (taskId && body.task_id!==taskId))throw new Error('复盘记录与当前研究不匹配')
  validatePage({...body?.research_attempts_page,items:body?.research_attempts},pageSize)
  validatePage({...body?.dataset_reviews_page,items:body?.dataset_reviews},reviews?.pageSize??pageSize)
  return body
}
const validTaskId = id => typeof id==='string' && /^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/.test(id)

function checkOperationId(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('请输入原操作号的 32 位标识')
}

function launchReceipt(body, operationId) {
  if (body?.operation_id !== operationId || typeof body.accepted !== 'boolean' ||
      (body.deleted !== undefined && typeof body.deleted !== 'boolean')) throw new Error('启动回执与原操作不匹配')
  if (!body.accepted || body.deleted) {
    if (body.task_id != null || body.current != null || (body.deleted && !body.accepted))
      throw new Error('启动回执中的任务信息不一致')
    return body
  }
  const current = body.current
  if (!validTaskId(body.task_id) ||
      (current?.task_id !== undefined && current.task_id !== body.task_id) ||
      (current?.operation_id !== undefined && current.operation_id !== operationId))
    throw new Error('启动回执缺少匹配的任务标识')
  return body
}
export async function readLaunchOperation(operationId) {
  checkOperationId(operationId)
  const {body}=await getJson('/api/launch?'+new URLSearchParams({operation_id:operationId}))
  return launchReceipt(body, operationId)
}

export async function issuePlan(payload) { return (await postJson('/api/plan', payload)).body }
export async function issueLaunch(payload) {
  checkOperationId(payload.operation_id)
  const {body} = await postJson('/api/launch', payload)
  const receipt = launchReceipt(body, payload.operation_id)
  if (!receipt.accepted) throw new Error('未收到明确的研究受理回执')
  return receipt
}
export async function issueTaskAction(payload) { return (await postJson('/api/tasks', payload)).body }
export async function saveCredentials({ username, password }) {
  return (await postJson('/api/credentials', { username: username.trim(), password })).body
}
export async function loginBrain({ source, username, password }) {
  const payload = source ? { source } : { username: username.trim(), password }
  return (await postJson('/api/credentials/login', payload)).body
}
export async function forgetBrain() {
  return (await postJson('/api/credentials/forget', {})).body
}

function taskPath(taskId,view){
  if(!validTaskId(taskId))throw new Error('Task ID 无效')
  return '/api/tasks/'+taskId+'/'+view
}
export async function readTaskAction(taskId,actionId) {
  if(!/^[a-f0-9]{32}$/.test(actionId))throw new Error('原动作号无效')
  const {body}=await getJson(taskPath(taskId,'actions/'+actionId))
  if(body?.action_id!==actionId || !body.accepted || (!body.deleted && body.task_id!==taskId))
    throw new Error('没有匹配的续作回执，请保留原动作号')
  return body
}
export async function readDisposition(taskId,operationId,{signal}={}){
  if(typeof operationId!=='string'||!operationId.trim()||operationId.includes('\0'))throw new Error('原处置号无效')
  const suffix=/^[a-f0-9-]+$/i.test(operationId)?'/'+operationId:'?'+new URLSearchParams({operation_id:operationId})
  const {body}=await getJson(taskPath(taskId,'dispositions'+suffix),{signal})
  if(body?.operation_id!==operationId || (body.status!=='DELETED' && (body.task_id!==taskId ||
      !body.current_batch || !Array.isArray(body.available_actions))))throw new Error('处置回执不匹配，请保留原操作号')
  return body
}
export async function readQueueAction(operationId) {
  const {body}=await getJson('/api/queue-action?'+new URLSearchParams({operation_id:operationId}))
  if(body?.operation_id!==operationId || !body.accepted)throw new Error('尚未确认账号操作')
  return body
}
async function taskEvidence(taskId,view,{signal,overview,batches,datasets}={}){
  const params=new URLSearchParams(overview ? {view:'overview'} :
    {...collectionParams('batches',batches),...collectionParams('datasets',datasets)})
  const path=taskPath(taskId,view)
  const {body}=await getJson(params.size ? path+'?'+params : path,{signal})
  for(const [name,options] of Object.entries({batches,datasets})){
    if(options)validatePage({...body?.[name+'_page'],items:body?.[name]},options.pageSize??20)
  }
  return body
}
export async function readTaskDetail(taskId,options){
  const body=await taskEvidence(taskId,'detail',options)
  if(body?.task_id!==taskId||!Array.isArray(body.available_actions))throw new Error('任务详情身份契约不匹配')
  return body
}
export async function readTaskEvents(taskId,{page=1,pageSize=20,pageVersion,signal}={}){
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize)})
  if(pageVersion)params.set('page_version',pageVersion)
  const path=taskPath(taskId,'events')
  const {body}=await getJson(page===1 && pageSize===20 && !pageVersion ? path : path+'?'+params,{signal})
  if(!Array.isArray(body?.events) || (body.task_id!==undefined && body.task_id!==taskId))
    throw new Error('任务事件格式无效')
  if(body.total===undefined)return {items:body.events,total:body.events.length,page:1,page_size:pageSize,total_pages:1}
  return validatePage({...body,items:body.events},pageSize)
}

export async function readSimulationPage({page=1,pageSize=20,q='',direction='desc',taskId,ids,verifiedOnly=false,pageVersion,signal}={}) {
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction})
  if(taskId)params.set('task_id',taskId)
  if(ids!==undefined)params.set('ids',JSON.stringify(ids))
  if(verifiedOnly)params.set('verified_only','1')
  if(pageVersion)params.set('page_version',pageVersion)
  const {body}=await getJson('/api/simulation-results?'+params,{signal})
  if(body?.inventory_scope!=='LOCAL_INTENT_EVIDENCE' || (taskId && body.items?.some(row=>row.task_id!==taskId)))throw new Error('回测证据范围不匹配')
  return validatePage(body,pageSize)
}

export async function readPrestudyResults(taskId,{page=1,pageSize=20,q='',direction='desc',pageVersion,signal}={}){
  const params=new URLSearchParams({task_id:taskId,page:String(page),page_size:String(pageSize),q,direction})
  if(pageVersion)params.set('page_version',pageVersion)
  const {body}=await getJson('/api/prestudy-results?'+params,{signal})
  if(body?.task_id!==taskId||body.source!=='LOCAL_PRESTUDY_EVIDENCE'||body.items?.some(row=>row.task_id!==taskId))throw new Error('字段预研结果契约不匹配')
  return validatePage(body,pageSize)
}
