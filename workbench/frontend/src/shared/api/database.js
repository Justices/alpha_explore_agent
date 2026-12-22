import {getJson, postJson} from './http.js'

export async function databasePage(area, task, offset, signal) {
  const params = new URLSearchParams({area, offset: String(offset), limit: '25'})
  if (task) params.set('task', task)
  const {body} = await getJson('/api/database?' + params, {signal})
  if (body?.area !== area || body.offset !== offset || body.limit !== 25 ||
      !Array.isArray(body.rows) || body.rows.length > body.limit || typeof body.more !== 'boolean' ||
      body.rows.some(row => !row?.identity || !row.attrs || typeof row.attrs !== 'object')) {
    throw new Error('研究库分页结果异常，请刷新后核对')
  }
  return body
}

export async function deleteDatabaseTask(row) {
  const {revision, launch_id, contract_version} = row.attrs
  const {body} = await postJson('/api/database/delete', {
    task_id: row.task, revision, launch_id, contract_version, confirm: true
  })
  if (body?.task_id !== row.task || body?.status !== 'deleted') throw new Error('无法核对删除回执，请刷新后检查')
  return body
}

export async function exportDatabaseRecord(id, expected) {
  const response = await fetch('/api/database/export?' + new URLSearchParams({id}), {cache: 'no-store'})
  if (!response.ok || response.headers.get('Content-Type') !== 'application/octet-stream') {
    throw new Error('无法导出原件，请核对权限和记录状态')
  }
  if (expected && response.headers.get('ETag') !== expected) throw new Error('记录在导出期间已更新，请刷新后重试')
  const data = await response.arrayBuffer()
  const hash = await crypto.subtle.digest('SHA-256', data)
  const digest = Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join('')
  if (response.headers.get('ETag') !== '"' + digest + '"') throw new Error('原件摘要不一致，已取消导出')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([data], {type:'application/octet-stream'}))
  link.download = id === 'manual' ? 'alpha-research-workbench-v1.json' : id + '.json'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href), 1000)
}
