import { getJson, postJson } from './http.js'
import { validatePage } from './pagination.js'
import {appendFieldFilters,validateFieldFilters} from '../catalog/field-filters.js'

// The Workbench backend remains the only catalog/cache/platform reader.
function datasetPageParams({ region, delay, universe = '' }) {
  if (!region || !['0','1'].includes(String(delay)) || (universe && typeof universe !== 'string')) {
    throw new Error('必须选择平台认可的 Region / Delay')
  }
  return new URLSearchParams({region, delay:String(delay), ...(universe ? {universe} : {})})
}

function scopeParams({ region, delay, universe }) {
  if (!region || !['0','1'].includes(String(delay)) || !universe) {
    throw new Error('必须选择平台认可的 Region / Delay / Universe')
  }
  return new URLSearchParams({region, delay:String(delay), universe})
}
export async function catalogSettings({ refresh = false, signal } = {}) {
  const { body } = await getJson('/api/catalog/settings' + (refresh ? '?refresh=1' : ''), {signal})
  if (!Array.isArray(body?.scopes) || body.source !== 'BRAIN') throw new Error('平台设置响应缺少原始证据')
  return body
}
export async function catalogDatasetPage(scope,{category='',refresh=false,signal,page=1,pageSize=20,q='',direction='asc',includeIds=false}={}){
  const p=datasetPageParams(scope)
  if(category)p.set('category',category)
  if(refresh)p.set('refresh','1')
  if(includeIds)p.set('include_ids','1')
  p.set('page',String(page));p.set('page_size',String(pageSize));p.set('q',q);p.set('direction',direction)
  const {body}=await getJson('/api/catalog/datasets?'+p,{signal})
  validatePage(body,pageSize)
  if(!Array.isArray(body.datasets)||!Array.isArray(body.categories)||typeof body.complete!=='boolean'||
     body.count_is_partial!==!body.complete||!Array.isArray(body.missing_universes))
    throw new Error('Dataset 分页目录响应格式不完整')
  if(body.region!==scope.region || body.delay!==Number(scope.delay) ||
     body.universe!==(scope.universe || null))
    throw new Error('Dataset 目录范围与当前选择不一致')
  if(category&&body.items.some(row=>!Array.isArray(row.categories)||!row.categories.includes(category)))
    throw new Error('Dataset 目录包含不属于当前 Category 的记录')
  if(!digest(body.catalog_version)||!Number.isInteger(body.catalog_count)||body.catalog_count<body.total)
    throw new Error('Dataset 目录缺少版本或完整数量，请重新读取')
  if(includeIds){
    const ids=new Set(Array.isArray(body.dataset_ids)?body.dataset_ids:[])
    if(!Array.isArray(body.dataset_ids)||ids.size!==body.catalog_count||ids.size!==body.dataset_ids.length||
       body.dataset_ids.some(id=>typeof id!=='string'||!id)||body.items.some(row=>!ids.has(row.id)))
      throw new Error('Dataset 选择范围与目录版本不一致')
  }
  return body
}
// Explicit field lists may name Datasets outside the displayed page. Keep the
// lookup read-only and reject a different snapshot before preparing the plan.
export async function confirmDatasetMembers(scope,ids,version,signal){
  const missing=new Set(ids)
  if(!missing.size)return
  const result=await catalogDatasetPage(scope,{signal,pageSize:1,includeIds:true})
  if(!result.complete||result.catalog_version!==version)
    throw new Error('Dataset 目录已变化或不完整，请重新读取目录后核对。')
  for(const id of result.dataset_ids)missing.delete(id)
  if(missing.size)throw new Error('当前目录中没有这些 Dataset，请核对 '+[...missing].join('、'))
}
export async function catalogFields(scope, { category = '', datasetId = '', q = '', profile = false,
  type = '', filters = {}, cursor = null, pageSize = 25, refresh = false, signal } = {}) {
  if (refresh && cursor) throw new Error('刷新字段目录必须从首页开始')
  const p = scopeParams(scope)
  if (category) p.set('category',category)
  if (datasetId) p.set('dataset_id',datasetId)
  if (profile) p.set('profile','1')
  if (q) p.set('q',q)
  if (type) p.set('field_type',type)
  const filterError=validateFieldFilters(filters);if(filterError)throw new Error(filterError)
  appendFieldFilters(p,filters)
  if(filters.platform_filter===true)p.set("filter_source","platform")
  if (cursor) p.set('cursor',cursor)
  p.set('page_size',String(pageSize))
  if (refresh) p.set('refresh','1')
  const {body} = await getJson('/api/catalog/fields?' + p, {signal})
  if (!Array.isArray(body?.items) || !Array.isArray(body.datasets) ||
      typeof body.complete !== 'boolean' || !Number.isInteger(body.partition_count) ||
      !Number.isInteger(body.completed_partitions) || body.scan_mode !== 'sequential_dataset_partitions' ||
      (body.next_cursor !== null && typeof body.next_cursor !== 'string')) {
    throw new Error('字段目录游标或分区响应不完整')
  }
  if(!sameScope(body.scope,scope)||(datasetId&&body.partition_dataset_id!==datasetId)||
     body.items.some(row=>row.dataset_id!==body.partition_dataset_id||!digest(row.definition_sha256)))
    throw new Error('字段目录范围或字段定义与当前选择不一致')
  if(profile&&body.items.some(row=>!row.diagnostics||!row.diagnostic_progress||!row.semantic_status))
    throw new Error('当前字段缺少画像或诊断信息，请重新读取')
  return body
}
export async function categoryStructure(scope, { category = '', refresh = false, signal,
  page = 1, pageSize = 20, q = '', direction = 'asc' } = {}) {
  const p = scopeParams(scope)
  p.set('kind','categories')
  if (category) p.set('category',category)
  if (refresh) p.set('refresh','1')
  p.set('page',String(page));p.set('page_size',String(pageSize))
  p.set('q',q);p.set('direction',direction)
  const {body} = await getJson('/api/data-profiles/structure?' + p, {signal})
  if (!Array.isArray(body?.items) || body.view !== (category ? 'category_members' : 'categories') ||
      (body.scope && !sameScope(body.scope, scope))) {
    throw new Error('Category 画像响应格式无效')
  }
  const pageBody=body.view==='categories'?body:{...body,items:body.items[0]?.datasets||[]}
  validatePage(pageBody,pageSize)
  if(category && (body.items.length>1 || body.items.some(row=>row.id!==category)))
    throw new Error('Category 成员分页契约不匹配')
  if(!category && body.scope_dataset_taxonomy?.status==='PROPOSED' &&
     (!sameScope(body.scope,scope) || !validScopeSummary(body))){
    // Keep native Category facts visible if optional knowledge cannot be verified.
    return {...body,scope_dataset_taxonomy:{status:'UNAVAILABLE'}}
  }
  return body
}

const digest = value => typeof value==='string' && /^[0-9a-f]{64}$/.test(value)
function sameScope(actual,scope){
  return actual?.region===scope.region && String(actual.delay)===String(scope.delay) &&
    actual.universe===scope.universe
}
function validScopeSummary(body){
  const {coverage,profile,sha256,catalog_sha256,sample_count}=body.scope_dataset_taxonomy
  const {total,classified,unclassified,conflicting}=coverage||{}
  return body.complete===true && digest(sha256) && digest(catalog_sha256) &&
    profile?.catalog_sha256===catalog_sha256 && digest(profile.rule_version) &&
    [total,classified,unclassified,conflicting].every(n=>Number.isInteger(n)&&n>=0) &&
    total===body.unique_dataset_count && classified+unclassified===total && conflicting<=classified &&
    (sample_count==null || (Number.isInteger(sample_count)&&sample_count>=0&&sample_count<=total))
}

export async function scopeDatasetMembers(scope,summary,{
  filter='all',page=1,pageSize=20,q='',version='',signal
}={}){
  if(summary?.status!=='PROPOSED'||!digest(summary.catalog_sha256)||!digest(summary.sha256)||
     (page>1&&!version)||(version&&!digest(version)))throw new Error('请重新查询全范围分类版本')
  const params=scopeParams(scope)
  params.set('kind','scope_members')
  params.set('catalog_sha256',summary.catalog_sha256)
  params.set('taxonomy_sha256',summary.sha256)
  params.set('filter',filter)
  params.set('q',q)
  params.set('page',String(page))
  params.set('page_size',String(pageSize))
  if(version)params.set('version',version)
  const {body}=await getJson('/api/data-profiles/structure?'+params,{signal})
  validatePage(body,pageSize)
  if(body.view!=='scope_members'||!sameScope(body.scope,scope)||body.filter!==filter||
     body.catalog_sha256!==summary.catalog_sha256||body.taxonomy_sha256!==summary.sha256||
     !digest(body.version)||(version&&body.version!==version)||
     body.items.some(row=>!row?.id||!Array.isArray(row.classification)||!Array.isArray(row.conflicting_axes))){
    throw new Error('全范围分类成员与查询版本不一致，请重新查询分类概览')
  }
  return body
}

export async function datasetStructure(scope, { datasetId, refresh = false, signal } = {}) {
  if (!datasetId) throw new Error('请选择需要分析的 Dataset')
  const p = scopeParams(scope)
  p.set('kind','dataset')
  p.set('dataset_id',datasetId)
  if (refresh) p.set('refresh','1')
  const {body} = await getJson('/api/data-profiles/structure?' + p, {signal})
  if (!body?.dataset || !Array.isArray(body?.storage_type_groups)) throw new Error('Dataset 画像响应格式无效')
  return body
}

export async function fieldMemberPage(scope,{datasetId,page=1,pageSize=25,q='',axis='',label='',version='',signal}={}){
  if(!datasetId)throw new Error('Dataset is required')
  const p=scopeParams(scope)
  p.set('dataset_id',datasetId);p.set('page',String(page));p.set('page_size',String(pageSize));p.set('q',q)
  if(axis||label){if(!axis||!label)throw new Error('Axis and label must be selected together');p.set('axis',axis);p.set('label',label)}
  if(version)p.set('version',version)
  const {body}=await getJson('/api/data-profiles/members?'+p,{signal})
  validatePage(body,pageSize)
  if(body.dataset_id!==datasetId||typeof body.version!=='string'||!Array.isArray(body.families))
    throw new Error('Field profile response does not match the selected Dataset')
  return body
}

export async function prepareFieldCatalog(scope, datasetIds) {
  const ids=Array.isArray(datasetIds)?[...new Set(datasetIds)]:[datasetIds]
  if (!ids.length || ids.some(id=>typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,120}$/.test(id))) {
    throw new Error('必须选择有效 Dataset 才能准备字段目录')
  }
  const body = {kind:'fields',region:scope.region,delay:Number(scope.delay),universe:scope.universe,dataset_ids:ids}
  const result = (await postJson('/api/catalog/pull',body)).body
  const remaining=new Set(ids)
  if(result?.source!=='BRAIN'||result.complete!==true||!Array.isArray(result.items)||
     result.items.some(row=>!remaining.delete(row?.dataset_id)||!Number.isInteger(row.count)||row.count<0)||
     remaining.size||result.count!==result.items.reduce((sum,row)=>sum+row.count,0))
    throw new Error('字段目录准备结果与所选 Dataset 不一致，请重新读取目录')
  return result
}

export async function prepareOperatorCatalog() {
  const result=(await postJson('/api/catalog/pull',{kind:'operators'})).body
  if(result?.source!=='BRAIN'||result.complete!==true||result.items?.length!==1||
     !Number.isInteger(result.count)||result.count<0||result.items[0]?.count!==result.count)
    throw new Error('算子目录准备响应格式无效')
  return result
}

// Account-bound local profiles; never use platform directory APIs as fallback.
export async function localDataProfiles({kind='scopes',scope,datasetId,q='',filters={},page=1,pageSize=25,pageVersion,signal}={}){
  if(!['scopes','datasets','fields'].includes(kind))throw new Error('本地画像类型无效')
  const p=new URLSearchParams({kind,page:String(page),page_size:String(pageSize),q})
  if(pageVersion)p.set('page_version',pageVersion)
  if(scope){for(const [key,value] of scopeParams(scope))p.set(key,value)}
  if(datasetId)p.set('dataset_id',datasetId)
  const filterError=validateFieldFilters(filters);if(filterError)throw new Error(filterError)
  if(kind==='fields')appendFieldFilters(p,filters)
  const {body}=await getJson('/api/data-profiles?'+p,{signal})
  validatePage(body,pageSize)
  if(body.source!=='LOCAL_CACHE_ONLY'||body.kind!==kind||!Array.isArray(body.scopes)||
     body.page!==Math.min(page,body.total_pages))
    throw new Error('本地画像证据契约不匹配')
  if(kind!=='scopes'){
    if(scope&&(!body.scope||body.scope.region!==scope.region||String(body.scope.delay)!==String(scope.delay)||body.scope.universe!==scope.universe))
      throw new Error('本地画像范围不匹配')
    if(datasetId&&(body.dataset_id!==datasetId||body.items.some(row=>(kind==='fields'?row.dataset_id:row.id)!==datasetId)))
      throw new Error('本地画像归属不匹配')
  }
  return body
}
