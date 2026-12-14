import { postJson } from './http.js'
export async function issueFieldPrestudy(payload) {
  const {body}=await postJson('/api/field-prestudy',payload)
  if (!body || !Array.isArray(body.tasks) || !['ADMITTED','PARTIAL'].includes(body.status)) {
    throw new Error('预研响应无法确认受理状态，必须回读任务状态')
  }
  return body
}
