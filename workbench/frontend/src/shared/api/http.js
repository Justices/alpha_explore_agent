export class ApiError extends Error {
  constructor(status, message) { super(message); this.name = 'ApiError'; this.status = status }
}
async function requestJson(method, path, { body, signal, headers = {} } = {}) {
  if (!path.startsWith('/api/')) throw new Error('Only local Workbench APIs are allowed')
  const response = await fetch(path, {
    method, credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal
  })
  if (response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() !== 'application/json') {
    throw new ApiError(response.status, '本地服务返回非 JSON 数据，请检查工作台端口与版本。')
  }
  let result
  try { result = await response.json() }
  catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError(response.status, '工作台接口返回了无效 JSON。')
  }
  if (!response.ok) {
    const error=new ApiError(response.status, result?.error || '请求失败（HTTP ' + response.status + '）')
    if(typeof result?.code==='string')error.code=result.code
    throw error
  }
  return { body: result, etag: response.headers.get('ETag'),
    ...(response.headers.get('X-Records-Source') === 'postgresql' ? {database:true} : {}) }
}
export function getJson(path, options) { return requestJson('GET', path, options) }
export function postJson(path, body, options) { return requestJson('POST', path, { ...options, body }) }
