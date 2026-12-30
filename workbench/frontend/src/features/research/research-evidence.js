import {scopeLabel, statusLabel, localTime} from '../../shared/ui/research-labels.js'

export function attributionLabel(state){
  return ({pending:'待归因',partial:'部分完成',complete:'已完成',unresolved:'未决'})[state] || '无归因记录'
}

// A native run can be a child of a Regular task. Keep both identities and states.
export function researchEvidenceRows(items) {
  return items.map(({task_id, status, record})=>{
    if (!record?.run_id || !task_id || record.task_id!==task_id ||
        !['super','optimization'].includes(record.workflow)) {
      throw new Error('原生执行证据与任务不匹配')
    }
    return {
      id: record.run_id, taskId: task_id,
      kind: record.workflow==='super' ? 'Super' : '优化运行',
      scope: scopeLabel(record.task_scope), sourceAlphaId: record.source_alpha_id,
      status: statusLabel(record.status), taskStatus: statusLabel(status),
      attempts: record.batches_attempted, completed: record.batches_completed,
      objective: record.objective, updated: localTime(record.updated_at), record
    }
  })
}
