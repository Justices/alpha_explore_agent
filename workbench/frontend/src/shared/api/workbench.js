import { getJson } from './http.js'

function ensureObject(value, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error(label + '返回格式无效')
  }
  return value
}

export async function readAgentStatus({view='full',...options}={}) {
  const { body } = await getJson('/api/status'+(view==='full'?'':'?'+new URLSearchParams({view})), options)
  return ensureObject(body, 'Agent 状态')
}

export async function readRecords(options) {
  const { body, etag, database } = await getJson('/api/workbench-records', options)
  if (body?.version !== 1 || !Array.isArray(body.cases) || !Array.isArray(body.alphas)) {
    throw new Error('工作台记录契约不匹配（期望 version=1）')
  }
  // Read-only trial must not write without the existing If-Match contract.
  return { records: body, etag, ...(database ? {database:true} : {}) }
}

export async function readLaunchStatus(options) {
  const { body } = await getJson('/api/launch', options)
  if (!body || typeof body !== 'object' || Array.isArray(body) || typeof body.status !== 'string') {
    throw new Error('当前启动状态返回格式无效')
  }
  return body
}

export async function readLaunches(options) {
  const { body } = await getJson('/api/launches', options)
  if (!Array.isArray(body?.items)) throw new Error('任务启动历史返回格式无效')
  return body.items
}

export async function readCredentialStatus(options) {
  const { body } = await getJson('/api/credentials', options)
  if (typeof body?.configured !== 'boolean') throw new Error('凭证状态返回格式无效')
  return body
}

export async function readLaunchHistory({page=1,pageSize=20,q='',signal}={}) {
  const {body}=await getJson('/api/launches?'+new URLSearchParams({page:String(page),page_size:String(pageSize),q}),{signal})
  if (!Array.isArray(body?.items)||!Number.isInteger(body.total)||body.total<0||
      !Number.isInteger(body.page)||!Number.isInteger(body.page_size)||body.page_size!==pageSize||
      !Number.isInteger(body.total_pages)||body.total_pages<1||body.page<1||
      body.page>body.total_pages||body.items.length>pageSize) throw new Error('启动历史分页契约不匹配')
  return body
}
