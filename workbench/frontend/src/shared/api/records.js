import { getJson, postJson } from './http.js'
import {validatePage} from './pagination.js'

// Optimistic project state CAS. A stale tab must never blindly overwrite records.
export async function saveRecords(payload, revision) {
  if (!/^"[0-9a-f]{64}"$/.test(revision || '')) throw new Error('必须先读取工作台记录版本 ETag')
  const {body, etag}=await postJson('/api/workbench-records',payload,{headers:{'If-Match':revision}})
  if (!/^"[0-9a-f]{64}"$/.test(etag || '')) throw new Error('保存回执缺少 ETag，状态待核对，禁止直接重试')
  if (body?.saved!==true||body.case_count!==payload.cases.length||body.alpha_count!==payload.alphas.length)
    throw new Error('保存回执与提交的手工记录不一致，请重新读取后核对')
  return {body,etag}
}

export async function readRecordPage(kind,{page=1,pageSize=20,q='',direction='asc',pageVersion,signal}={}){
  const params=new URLSearchParams({kind,page:String(page),page_size:String(pageSize),q,direction})
  if(pageVersion)params.set('page_version',pageVersion)
  const {body}=await getJson('/api/record-page?'+params,{signal})
  validatePage(body,pageSize)
  if(body.kind!==kind||body.source!=='postgresql'||typeof body.writable!=='boolean'||
     !/^"[0-9a-f]{64}"$/.test(body.revision||'')||!Number.isInteger(body.case_count)||!Number.isInteger(body.alpha_count))
    throw new Error('手工记录分页契约不匹配')
  return body
}
