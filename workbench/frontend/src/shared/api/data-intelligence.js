import { getJson, postJson } from './http.js'

function scopeQuery(scope) {
  if(!scope?.region||!['0','1'].includes(String(scope.delay))||!scope?.universe)
    throw new Error('请选择完整有效的平台范围')
  return new URLSearchParams({region:scope.region,delay:String(scope.delay),universe:scope.universe})
}

export async function classificationGraph(scope,{
  datasetId='',categoryId='',axis='',offset=0,limit=12,version=null,signal
}={}) {
  if(Boolean(datasetId)===Boolean(categoryId))throw new Error('图谱必须指定唯一 Dataset 或 Category')
  if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>50)
    throw new Error('图谱分页参数无效')
  const query=scopeQuery(scope)
  if(datasetId)query.set('dataset_id',datasetId)
  if(categoryId)query.set('category_id',categoryId)
  if(axis)query.set('axis',axis)
  query.set('offset',String(offset));query.set('limit',String(limit))
  if(version)query.set('version',version)
  const {body}=await getJson('/api/data-profiles/graph?'+query,{signal})
  if(!Array.isArray(body?.nodes)||!Array.isArray(body?.edges)||
      typeof body.root!=='string'||!/^[0-9a-f]{64}$/.test(body.version||'')||
      !Number.isSafeInteger(body.member_count)||!Number.isSafeInteger(body.offset)||
      !(body.next_offset===null||Number.isSafeInteger(body.next_offset)))
    throw new Error('分类关系图谱响应不完整')
  return body
}

export async function refreshTaxonomy(scope,target,expected) {
  const targetKeys=Object.keys(target||{}).filter(key=>target[key]!==undefined&&target[key]!==null&&target[key]!=='')
  if(targetKeys.length!==1||!['dataset_id','category_id'].includes(targetKeys[0])||
      typeof expected!=='string'||!/^[0-9a-f]{64}$/.test(expected))
    throw new Error('增量分类必须绑定唯一目标及当前知识版本')
  const query=scopeQuery(scope)
  const request={region:scope.region,delay:Number(scope.delay),universe:scope.universe,
    [targetKeys[0]]:target[targetKeys[0]],producer:'workbench-refresh',expected}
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
