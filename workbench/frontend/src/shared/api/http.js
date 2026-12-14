export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function getJson(path, { signal } = {}) {
  const response = await fetch(path, {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
    signal
  })
  const contentType = response.headers.get('Content-Type')?.split(';')[0]?.trim()
  if (contentType?.toLowerCase() !== 'application/json') {
    throw new ApiError(response.status, '本地服务返回了非 JSON 响应，请检查工作台端口。')
  }
  let body
  try {
    body = await response.json()
  } catch {
    throw new ApiError(response.status, '工作台接口返回了无效 JSON。')
  }
  if (!response.ok) {
    throw new ApiError(response.status, body?.error || '请求失败（HTTP ' + response.status + '）')
  }
  return { body, etag: response.headers.get('ETag') }
}
