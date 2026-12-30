// A document is bound once. A login change invalidates all requests from the old page.
let binding
let retired = false
const documentReads = new AbortController()
export function bindWorkspace(revision) {
  if (binding === undefined) { binding = revision ?? null; return }
  if (binding === (revision ?? null) || retired) return
  retired = true
  documentReads.abort()
  window.location.reload()
}
function stale() { return new DOMException('工作区已变化，请重新加载后核对原操作', 'AbortError') }

export class ApiError extends Error {
  constructor(status, message) { super(message); this.name = 'ApiError'; this.status = status }
}
// Only a definite rejection of this submission permits a new confirmation.
// Malformed responses, read misses and transport errors leave the original pending.
export function rejectedSubmission(error) {
  return error?.rejected===true
}
async function request(method, path, { body, signal, headers = {}, binary = false } = {}) {
  if (!path.startsWith('/api/')) throw new Error('Only local Workbench APIs are allowed')
  const credentialRequest = path.startsWith('/api/credentials')
  const expected = binding
  if (retired) throw stale()
  if (binary && !expected) throw new Error('工作区尚未确认，请重新加载后再导出。')
  const workspace = expected && !credentialRequest ? {'X-Expected-Workspace':expected} : {}
  if (method === 'GET' && !credentialRequest) {
    signal = signal ? AbortSignal.any([signal, documentReads.signal]) : documentReads.signal
  }
  const response = await fetch(path, {
    method, credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: binary ? 'application/octet-stream, application/json' : 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers, ...workspace },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal
  })
  if (binary && response.ok) {
    if (response.headers.get('Content-Type') !== 'application/octet-stream') throw new Error('无法核对导出文件格式')
    const data = await response.arrayBuffer()
    if (retired || binding !== expected || signal.aborted) throw stale()
    return { data, etag: response.headers.get('ETag'), revision: expected }
  }
  if (response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() !== 'application/json') {
    throw new ApiError(response.status, '本地服务返回非 JSON 数据，请检查工作台端口与版本。')
  }
  let result
  try { result = await response.json() }
  catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError(response.status, '工作台接口返回了无效 JSON。')
  }
  if (retired || (!credentialRequest && binding !== expected)) throw stale()
  if (!response.ok) {
    const error=new ApiError(response.status, result?.error || '请求失败（HTTP ' + response.status + '）')
    if(typeof result?.code==='string')error.code=result.code
    error.rejected=method==='POST' && typeof result?.error==='string' &&
      [400,401,403,409,412,415,422,428,429].includes(response.status) &&
      !['COMMIT_UNKNOWN','OPERATION_CONFLICT','TRANSPORT_CONFLICT','ACCOUNT_RUNTIME_BUSY'].includes(error.code)
    if(error.code==='DUPLICATE_RESEARCH'){
      error.rejected=error.rejected && response.status===409 && result.accepted===false &&
        !!body?.operation_id && result.operation_id===body.operation_id &&
        typeof result.existing_task_id==='string' && /^[0-9a-f]{32}$/.test(result.existing_task_id)
      if(error.rejected)error.existingTaskId=result.existing_task_id
    }
    if(error.code==='TRANSPORT_CONFLICT' && typeof result.conflict_id==='string'){
      error.conflictId=result.conflict_id
      error.message+='。核对号 '+result.conflict_id
    }
    if (Number.isFinite(result?.retry_after_seconds)) {
      error.retryAfterSeconds = result.retry_after_seconds
      error.message += '，请在 ' + error.retryAfterSeconds + ' 秒后重试'
    }
    throw error
  }
  return { body: result, etag: response.headers.get('ETag'),
    ...(response.headers.get('X-Records-Scope') === 'project' ? {database:true} : {}) }
}
// Only repeat a failed workspace read. Explicit platform reads and all commands
// have their own authorization and recovery contracts.
export async function getJson(path, options) {
  const expected=binding
  try {
    return await request('GET',path,options)
  } catch (error) {
    if (!expected || retired || binding!==expected || options?.signal?.aborted ||
        error.status!==503 || error.code!=='DATABASE_UNAVAILABLE' ||
        error.retryAfterSeconds!=null || path.startsWith('/api/credentials') ||
        path.startsWith('/api/models')) throw error
    const params=new URLSearchParams(path.split('?')[1])
    if (params.has('refresh') || params.has('filter_source')) throw error
    return request('GET',path,options)
  }
}
export function postJson(path, body, options) { return request('POST', path, { ...options, body }) }
export function getBinary(path, signal) { return request('GET', path, { binary:true, signal }) }
export async function verifyDownload(revision, signal) {
  const {body}=await getJson('/api/credentials',{signal})
  if (!revision || retired || signal?.aborted || binding!==revision || body?.workspace_revision!==revision)
    throw stale()
}
