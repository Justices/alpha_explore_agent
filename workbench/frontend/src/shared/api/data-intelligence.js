import { getJson, postJson } from './http.js'

// Older read models expose a digest alone. Never invent an ordinal, or
// silently downgrade an invalid ordinal to a digest-only approval.
export function taxonomyPredecessor(sha256,publicationNo) {
  if(typeof sha256!=='string'||!/^[a-f0-9]{64}$/.test(sha256))throw new Error('分类版本摘要无效')
  if(publicationNo==null)return sha256
  if(!Number.isSafeInteger(publicationNo)||publicationNo<1)throw new Error('分类发布序号无效，请重新读取当前分类')
  return {sha256,publication_no:publicationNo}
}

function scopeQuery(scope) {
  if(!scope?.region||!['0','1'].includes(String(scope.delay))||!scope?.universe)
    throw new Error('请选择完整有效的平台范围')
  return new URLSearchParams({region:scope.region,delay:String(scope.delay),universe:scope.universe})
}

export async function profileHistory(scope,target,{signal,offset=0,view='versions',sha}={}){
  const params=scopeQuery(scope)
  for(const [key,value] of Object.entries(target))if(value)params.set(key,value)
  if(sha)params.set('sha256',sha)
  else{params.set('view',view);params.set('offset',String(offset))}
  const {body}=await getJson('/api/intelligence/history?'+params,{signal})
  if(sha?body?.sha256!==sha||body?.evidence_status!=='VERIFIED_HISTORICAL':!Array.isArray(body?.items))
    throw new Error('知识版本或目录证据不可用')
  return body
}

export async function reviseTaxonomy(scope,target,expected,specification,reviews,reason,impact){
  const predecessor=typeof expected==='string'?taxonomyPredecessor(expected):
    taxonomyPredecessor(expected?.sha256,expected?.publication_no)
  const {body}=await postJson('/api/data-intelligence/taxonomy',{
    region:scope.region,delay:Number(scope.delay),universe:scope.universe,
    dataset_id:target.dataset_id||null,category_id:target.category_id||null,kind:target.kind,
    operation:impact?'revise':'preview',expected:predecessor,specification,reviews,reason,
    ...(impact?{impact_sha256:impact}:{})
  })
  if(impact?!['PUBLISHED','UNCHANGED'].includes(body?.status):body?.status!=='PREVIEW'||!body.impact_sha256)
    throw new Error('未取得可核对的修订结果')
  return body
}

export async function familyMembers(scope,dataset,family,taxonomy,{signal,page=1,q=''}={}){
  const params=scopeQuery(scope)
  for(const [k,v] of Object.entries({kind:'family_members',dataset_id:dataset,family_id:family,
    taxonomy_sha256:taxonomy,page,page_size:25,q}))params.set(k,String(v))
  const {body}=await getJson('/api/data-profiles/structure?'+params,{signal})
  if(body?.family_id!==family||body?.dataset_id!==dataset||body?.taxonomy_sha256!==taxonomy||
     body?.complete!==true||!Array.isArray(body?.items))throw new Error('字段族版本已变化，请重新读取')
  return body
}

export async function datasetProfile(scope,dataset,signal){
  const params=scopeQuery(scope)
  params.set('kind','dataset_profile')
  params.set('dataset_id',dataset)
  const {body}=await getJson('/api/data-profiles/structure?'+params,{signal})
  if(body?.status!=='NOT_PREPARED'&&body?.dataset?.id!==dataset)throw new Error('Dataset 画像目标不一致')
  return body
}

export function buildGraphQuery(scope,{
  datasetId='',categoryId='',axis='',offset=0,limit=12,version=null
}={}) {
  if(Boolean(datasetId)===Boolean(categoryId))throw new Error('图谱必须指定唯一 Dataset 或 Category')
  const target=datasetId||categoryId
  if(typeof target!=='string'||!/^[A-Za-z0-9_-]{1,120}$/.test(target))
    throw new Error('图谱目标标识无效')
  if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>50)
    throw new Error('图谱分页参数无效')
  if(axis&&(typeof axis!=='string'||axis.length>120))throw new Error('分类轴参数无效')
  if(version!==null&&(typeof version!=='string'||!/^[0-9a-f]{64}$/.test(version)))
    throw new Error('图谱版本摘要无效')
  const query=scopeQuery(scope)
  if(datasetId)query.set('dataset_id',datasetId)
  if(categoryId)query.set('category_id',categoryId)
  if(axis)query.set('axis',axis)
  query.set('offset',String(offset));query.set('limit',String(limit))
  if(version)query.set('version',version)
  return query
}

export async function classificationGraph(scope,options={}) {
  const {signal}=options
  const query=buildGraphQuery(scope,options)
  const {body}=await getJson('/api/data-profiles/graph?'+query,{signal})
  if(!Array.isArray(body?.nodes)||!Array.isArray(body?.edges)||
      typeof body.root!=='string'||!/^[0-9a-f]{64}$/.test(body.root)||!/^[0-9a-f]{64}$/.test(body.version||'')||
      !Number.isSafeInteger(body.member_count)||!Number.isSafeInteger(body.offset)||
      !(body.next_offset===null||Number.isSafeInteger(body.next_offset))||
      typeof body.complete!=='boolean'||!Number.isSafeInteger(body.omitted_classification_edges))
    throw new Error('分类关系图谱响应不完整')
  return body
}

export async function refreshTaxonomy(scope,target,expected) {
  const targetKeys=Object.keys(target||{}).filter(key=>target[key]!==undefined&&target[key]!==null&&target[key]!=='')
  const targetId=targetKeys.length===1?target[targetKeys[0]]:null
  if(targetKeys.length!==1||!['dataset_id','category_id'].includes(targetKeys[0])||
      typeof targetId!=='string'||!/^[A-Za-z0-9_-]{1,120}$/.test(targetId))
    throw new Error('增量分类必须绑定唯一有效目标及当前知识版本')
  const predecessor=typeof expected==='string'?taxonomyPredecessor(expected):
    taxonomyPredecessor(expected?.sha256,expected?.publication_no)
  scopeQuery(scope)
  const request={region:scope.region,delay:Number(scope.delay),universe:scope.universe,
    [targetKeys[0]]:target[targetKeys[0]],producer:'workbench-refresh',expected:predecessor}
  try {
    const {body}=await postJson('/api/data-intelligence/refresh-taxonomy',request)
    if(!body||!['PUBLISHED','UNCHANGED'].includes(body.status))
      throw new Error('分类更新未返回可确认的发布状态')
    return body
  } catch(error) {
    if(error.status===409)throw new Error('知识版本已变化或发生发布冲突；请重新读取当前分类后再操作')
    throw error
  }
}
