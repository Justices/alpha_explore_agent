import { postJson } from './http.js'

// Optimistic project state CAS. A stale tab must never blindly overwrite records.
export async function saveRecords(payload, revision) {
  if (!/^"[0-9a-f]{64}"$/.test(revision || '')) throw new Error('必须先读取工作台记录版本 ETag')
  const {body, etag}=await postJson('/api/workbench-records',payload,{headers:{'If-Match':revision}})
  if (!/^"[0-9a-f]{64}"$/.test(etag || '')) throw new Error('保存回执缺少 ETag，状态待核对，禁止直接重试')
  return {body,etag}
}
