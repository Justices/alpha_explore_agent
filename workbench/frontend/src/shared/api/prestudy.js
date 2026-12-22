import { getJson, postJson } from './http.js'
export async function issueFieldPrestudy(payload) {
  const {body}=await postJson('/api/field-prestudy',payload)
  if (!body || !Array.isArray(body.tasks) || !['ADMITTED','PARTIAL'].includes(body.status)) {
    throw new Error('预研响应无法确认受理状态，必须回读任务状态')
  }
  return body
}

export async function previewDiagnosticFill(target,signal) {
  const params=new URLSearchParams({kind:'diagnostic_gaps',...target})
  const {body}=await getJson('/api/data-profiles?'+params,{signal})
  const expected=new Set(target.requested.split(','))
  if(body?.target_sha256!==target.target_sha256 || !/^[a-f0-9]{64}$/.test(body.plan_sha256) ||
     body.operation_id!==body.plan_sha256.slice(0,32) || !Array.isArray(body.missing) ||
     body.missing.some(item=>!expected.delete(item?.key))) {
    throw new Error('补测计划与当前字段不一致，请重新读取诊断')
  }
  return body
}

export async function startDiagnosticFill(target,plan) {
  const {body}=await postJson('/api/field-prestudy',{
    ...target,mode:'fill_missing',plan_sha256:plan.plan_sha256,
    operation_id:plan.operation_id,allow_brain_simulation:true,
  })
  if(!body?.task_id || (body.operation_id??body.task_id)!==plan.operation_id || body.max_simulations!==plan.missing.length) {
    throw new Error('未取得匹配的补测受理回执')
  }
  return body
}
