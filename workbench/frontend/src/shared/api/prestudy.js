import { getJson, postJson } from './http.js'

function validReceipt(body,operationId) {
  return body?.operation_id===operationId && Array.isArray(body.tasks) && !!body.tasks.length &&
    ['ADMITTED','PARTIAL'].includes(body.status) &&
    body.tasks.every(t=>typeof t?.accepted==='boolean' && t.operation_id && t.dataset_id &&
      (!t.accepted || t.task_id || t.deleted)) && (body.status==='ADMITTED')===body.tasks.every(t=>t.accepted)
}
export async function issueFieldPrestudy(payload) {
  const {body}=await postJson('/api/field-prestudy',payload)
  if (!validReceipt(body,payload.operation_id)) {
    throw new Error('预研响应无法确认受理状态，必须回读任务状态')
  }
  return body
}

export async function previewDiagnosticFill(target,signal) {
  const params=new URLSearchParams({kind:'diagnostic_gaps',...target})
  const {body}=await getJson('/api/data-profiles?'+params,{signal})
  const expected=new Set(target.requested.split(','))
  if(body?.target_sha256!==target.target_sha256 || !/^[a-f0-9]{64}$/.test(body.gap_sha256) ||
     !Array.isArray(body.missing) ||
     body.missing.some(item=>!expected.delete(item?.key))) {
    throw new Error('补测计划与当前字段不一致，请重新读取诊断')
  }
  return body
}

export async function startDiagnosticFill(target,plan) {
  const {body}=await postJson('/api/field-prestudy',{
    ...target,mode:'fill_missing',gap_sha256:plan.gap_sha256,
    operation_id:plan.operation_id,allow_brain_simulation:true,
  })
  if(!body?.task_id || body.accepted!==true || body.operation_id!==plan.operation_id ||
     body.gap_sha256!==plan.gap_sha256 || body.max_simulations!==plan.missing.length) {
    throw new Error('未取得匹配的补测受理回执')
  }
  return body
}

export async function readPrestudyReceipt(operationId,{signal}={}) {
  if(!/^[a-f0-9]{32}$/.test(operationId)) throw new Error('原操作号无效')
  const {body}=await getJson('/api/field-prestudy?'+new URLSearchParams({operation_id:operationId}),{signal})
  if(!validReceipt(body,operationId)) throw new Error('暂未查到完整的原受理记录，请保留原操作号')
  return body
}
