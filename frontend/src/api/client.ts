export interface ApiErrorPayload {
  code: string
  message: string
  retry_after_sec: number | null
}

export interface ApiEnvelope<T> {
  ok: boolean
  data?: T
  error?: ApiErrorPayload
  meta?: { server_time?: string }
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly retryAfterSec: number | null

  constructor(
    status: number,
    code: string,
    message: string,
    retryAfterSec: number | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.retryAfterSec = retryAfterSec
  }
}

let csrfToken: string | null = null

export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

export function getCsrfToken(): string | null {
  return csrfToken
}

export interface CsrfResult {
  mode: 'anonymous' | 'session'
  csrf_token: string
  expires_in_sec: number
}

export async function refreshCsrf(): Promise<CsrfResult> {
  let response: Response
  try {
    response = await fetch('/api/v1/auth/csrf', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '网络连接失败，请稍后重试')
  }
  const payload = (await response.json().catch(() => null)) as ApiEnvelope<CsrfResult> | null
  if (!response.ok || !payload?.ok || !payload.data) {
    const error = payload?.error
    throw new ApiError(
      response.status,
      error?.code ?? 'CSRF_FETCH_FAILED',
      error?.message ?? '安全校验初始化失败，请刷新页面重试',
      error?.retry_after_sec ?? null,
    )
  }
  csrfToken = payload.data.csrf_token
  return payload.data
}

async function ensureCsrfToken(): Promise<string> {
  if (csrfToken) {
    return csrfToken
  }
  const result = await refreshCsrf()
  return result.csrf_token
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase()
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    headers['X-CSRF-Token'] = await ensureCsrfToken()
  }

  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '网络连接失败，请稍后重试')
  }

  const payload = (await response.json().catch(() => null)) as ApiEnvelope<T> | null
  if (!response.ok || !payload?.ok) {
    const error = payload?.error
    const retryHeader = response.headers?.get?.('Retry-After') ?? null
    const retryAfter =
      error?.retry_after_sec ?? (retryHeader ? Number.parseInt(retryHeader, 10) : null)
    if (response.status === 403 && error?.code === 'CSRF_INVALID') {
      csrfToken = null
    }
    throw new ApiError(
      response.status,
      error?.code ?? 'HTTP_ERROR',
      error?.message ?? '请求失败，请稍后重试',
      Number.isFinite(retryAfter) ? retryAfter : null,
    )
  }
  return payload.data as T
}
