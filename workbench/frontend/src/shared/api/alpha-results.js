import {getJson} from './http.js'
import {validatePage} from './pagination.js'

function validateIdentities(source,items){
  const seen=new Set()
  for(const item of items){
    if(typeof item?.id!=='string'||!item.id||seen.has(item.id))throw new Error('Alpha 成果标识缺失或重复')
    seen.add(item.id)
    if(source==='agent'){
      if(item.entry?.alpha_id!==item.id||item.alphaId!==item.id||!item.candidateId||item.candidateId!==item.entry.candidate_id)
        throw new Error('Alpha 成果标识不一致')
    }else if(item.alpha?.id!==item.id||!item.case?.id||item.alpha.caseId!==item.case.id){
      throw new Error('手工记录关联标识不一致')
    }
  }
}

export async function readAlphaPage(source,{page=1,pageSize=20,q='',direction='asc',filters={},ids,taskId,pageVersion,signal}={}){
  if(!['agent','manual'].includes(source))throw new Error('Alpha 来源无效')
  const params=new URLSearchParams({source,page:String(page),page_size:String(pageSize),direction})
  for(const [key,value] of Object.entries(filters)){
    if(value!==''&&value!=null)params.set(key==='query'?'q':key,String(value))
  }
  if(taskId)params.set('task_id',taskId)
  if(pageVersion)params.set('page_version',pageVersion)
  if(q)params.set('q',q)
  if(ids!==undefined){
    if(!Array.isArray(ids)||ids.length<1||ids.length>4||ids.some(id=>typeof id!=='string'||!id||id.length>200)||new Set(ids).size!==ids.length)
      throw new Error('对比最多选择四个不同的 Alpha ID')
    params.set('ids',JSON.stringify(ids))
  }
  const {body}=await getJson('/api/alpha-results?'+params,{signal})
  validatePage(body,pageSize)
  if(!['regions','workflows','statuses','metrics'].every(key=>Array.isArray(body.options?.[key]))||
     (source==='agent'&&!['available','unavailable'].includes(body.pool?.status))||
     (source==='manual'&&!/^"[0-9a-f]{64}"$/.test(body.revision||'')))
    throw new Error('Alpha 成果查询契约不匹配')
  validateIdentities(source,body.items)
  return body
}
