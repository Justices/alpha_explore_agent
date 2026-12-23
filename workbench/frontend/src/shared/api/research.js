import { getJson, postJson } from './http.js'
import { validatePage } from './pagination.js'
import { catalogSettings, catalogDatasets } from './catalog.js'
export async function listModels() {
  const { body } = await getJson('/api/models')
  if (!Array.isArray(body?.entries)) throw new Error('模型注册中心格式无效')
  return body.entries
}
export const platformSettings = (refresh = false) => catalogSettings({refresh})
export const platformDatasets = (args) => catalogDatasets(args, {
  category:args.category || '',refresh:args.refresh === true,signal:args.signal
})

export function mergePlatformDatasetCatalogs(entries) {
  if (!Array.isArray(entries) || !entries.length) throw new Error('没有可合并的平台 Dataset 目录')
  const datasets = new Map(), categories = new Map(), missing = new Set()
  for (const {universe,data} of entries) {
    if (!data || !Array.isArray(data.datasets) || !Array.isArray(data.categories)) throw new Error('平台 Dataset 分区响应格式无效：'+universe)
    for (const value of data.missing_universes || []) missing.add(value)
    if (data.complete !== true) missing.add(universe)
    for (const category of data.categories) {
      const id=category?.id
      if (typeof id === 'string' && id) categories.set(id,{...(categories.get(id)||{}),...category})
    }
    for (const row of data.datasets) {
      if (typeof row?.id !== 'string' || !row.id) continue
      const previous=datasets.get(row.id)||{}
      datasets.set(row.id,{
        ...previous,...row,
        categories:[...new Set([...(previous.categories||[]),...(row.categories||[])])],
        universes:[...new Set([...(previous.universes||[]),...(row.universes||[]),universe])]
      })
    }
  }
  const cacheStatuses=[...new Set(entries.map(item=>item.data.cache_status).filter(Boolean))]
  const observed=[...new Set(entries.map(item=>item.data.observed_at).filter(Boolean))]
  return {
    source:'BRAIN',complete:entries.every(item=>item.data.complete===true),
    datasets:[...datasets.values()],categories:[...categories.values()],
    missing_universes:[...missing],universes:entries.map(item=>item.universe),
    cache_status:cacheStatuses.length===1?cacheStatuses[0]:cacheStatuses.length?'mixed':null,
    observed_at:observed.length===1?observed[0]:null
  }
}

export async function platformDatasetsForScope({region,universe='',universes=[],category='',refresh=false,signal}) {
  if (typeof region !== 'string' || !region.trim()) throw new Error('必须选择 Region')
  const targets=universe?[universe]:[...new Set(universes)]
  if (!targets.length) throw new Error('当前 Region 没有可读取的 Regular Universe')
  const entries=await Promise.all(targets.map(async value=>({
    universe:value,data:await platformDatasets({region,delay:1,universe:value,category,refresh,signal})
  })))
  return mergePlatformDatasetCatalogs(entries)
}
export async function readSlots() { return (await getJson('/api/slots')).body }
export async function readTasks() {
  const { body } = await getJson('/api/tasks')
  if (!Array.isArray(body?.items)) throw new Error('受管任务列表格式无效')
  return body
}
export async function readTaskPage({page=1,pageSize=20,q='',direction='desc',kind='all',signal}={}){
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction,kind,view:'summary'})
  const {body}=await getJson('/api/tasks?'+params,{signal})
  return validatePage(body,pageSize)
}
async function readResearchHistory(path,{page=1,pageSize=20,q='',direction='desc',taskId,owner='all',signal}={}){
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction,owner})
  if(taskId)params.set('task_id',taskId)
  const {body}=await getJson(path+'?'+params,{signal})
  return validatePage(body,pageSize)
}
export const readCampaignPage = options => readResearchHistory('/api/campaigns', options)
export const readRuntimePage = options => readResearchHistory('/api/runtime-history', options)
export async function readCampaignDetail(id, taskId, {view='subtasks',page=1,pageSize=20,q='',direction='asc',signal}={}) {
  const {body}=await getJson('/api/campaign-detail?'+new URLSearchParams({
    id,task_id:taskId||'',view,page:String(page),page_size:String(pageSize),q,direction
  }),{signal})
  if(body?.campaign_id!==id||body?.view!==view)throw new Error('Campaign 详情身份契约不匹配')
  validatePage(body,pageSize)
  return body
}
export async function readSummary(id, taskId, {page=1,pageSize=20,q='',direction='desc',signal}={}) {
  const {body}=await getJson('/api/research-summary?'+new URLSearchParams({
    id,task_id:taskId||'',page:String(page),page_size:String(pageSize),q,direction
  }),{signal})
  const p=body?.research_attempts_page
  if(!Array.isArray(body?.research_attempts)||!Number.isInteger(p?.page)||p.page<1||
     p.page_size!==pageSize||!Number.isInteger(p.total)||p.total<0||
     !Number.isInteger(p.total_pages)||p.total_pages!==Math.max(1,Math.ceil(p.total/pageSize))||
     p.page>p.total_pages||body.research_attempts.length!==Math.min(pageSize,Math.max(0,p.total-(p.page-1)*pageSize))){
    throw new Error('研究漏斗尝试分页契约不匹配')
  }
  return body
}
export async function readLaunchOperation(operationId) {
  if(!/^[a-f0-9]{32}$/.test(operationId))throw new Error('请输入原操作号的 32 位标识')
  const {body}=await getJson('/api/launch?'+new URLSearchParams({operation_id:operationId}))
  if(body?.operation_id!==operationId || typeof body.accepted!=='boolean')throw new Error('操作回执不匹配')
  return body
}

export async function issuePlan(payload) { return (await postJson('/api/plan', payload)).body }
export async function issueLaunch(payload) { return (await postJson('/api/launch', payload)).body }
export async function issueTaskAction(payload) { return (await postJson('/api/tasks', payload)).body }
export async function saveCredentials({ username, password }) {
  return (await postJson('/api/credentials', { username: username.trim(), password })).body
}

function taskPath(taskId,view){
  if(!/^[0-9a-f]{32}$/.test(taskId||''))throw new Error('Task ID 无效')
  return '/api/tasks/'+taskId+'/'+view
}
export async function readTaskDetail(taskId,{signal}={}){
  const {body}=await getJson(taskPath(taskId,'detail'),{signal})
  if(body?.task_id!==taskId||!Array.isArray(body.available_actions))throw new Error('任务详情身份契约不匹配')
  return body
}
export async function readTaskEvidence(taskId,{signal}={}){
  return (await getJson(taskPath(taskId,'status'),{signal})).body
}
export async function readTaskEvents(taskId,{signal}={}){
  const {body}=await getJson(taskPath(taskId,'events'),{signal})
  if(!Array.isArray(body?.events))throw new Error('任务事件格式无效')
  return body.events
}

export async function readSimulationPage({page=1,pageSize=20,q='',direction='desc',taskId,ids,verifiedOnly=false,signal}={}) {
  const params=new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction})
  if(taskId)params.set('task_id',taskId)
  if(ids!==undefined)params.set('ids',JSON.stringify(ids))
  if(verifiedOnly)params.set('verified_only','1')
  const {body}=await getJson('/api/simulation-results?'+params,{signal})
  if(body?.inventory_scope!=='LOCAL_INTENT_EVIDENCE')throw new Error('回测证据范围不匹配')
  return validatePage(body,pageSize)
}

export async function readPrestudyResults(taskId,{page=1,pageSize=20,q='',direction='desc',signal}={}){
  const params=new URLSearchParams({task_id:taskId,page:String(page),page_size:String(pageSize),q,direction})
  const {body}=await getJson('/api/prestudy-results?'+params,{signal})
  if(body?.task_id!==taskId||body.source!=='LOCAL_PRESTUDY_EVIDENCE')throw new Error('字段预研结果契约不匹配')
  return validatePage(body,pageSize)
}
