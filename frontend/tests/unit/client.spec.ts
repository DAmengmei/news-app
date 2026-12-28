import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  apiRequest,
  getCsrfToken,
  refreshCsrf,
  setCsrfToken,
} from '../../src/api/client'

function jsonResponse(
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): Response {
  const normalized = Object.fromEntries(
    Object.entries(headers).map(([key, value]) => [key.toLowerCase(), value]),
  )
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name: string) => normalized[name.toLowerCase()] ?? null,
    },
    json: async () => body,
  } as unknown as Response
}

function callAt(fetchMock: ReturnType<typeof vi.fn>, index = 0): {
  url: string
  init: RequestInit
} {
  const [url, init] = fetchMock.mock.calls[index] as [string, RequestInit]
  return { url, init }
}

describe('API client', () => {
  afterEach(() => {
    setCsrfToken(null)
    vi.unstubAllGlobals()
  })

  it('unwraps a successful envelope and sends same-origin credentials', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(200, {
        ok: true,
        data: { id: 7, email: 'member@example.test' },
        meta: { server_time: '2026-12-28T00:00:00Z' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const data = await apiRequest<{ id: number; email: string }>('/me')

    expect(data).toEqual({ id: 7, email: 'member@example.test' })
    const { url, init } = callAt(fetchMock)
    expect(url).toBe('/api/v1/me')
    expect(init.method).toBe('GET')
    expect(init.credentials).toBe('same-origin')
    const headers = init.headers as Record<string, string>
    expect(headers['X-CSRF-Token']).toBeUndefined()
  })

  it('turns an error envelope into ApiError with code, status and retry time', async () => {
    setCsrfToken('valid-csrf')
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        429,
        {
          ok: false,
          error: {
            code: 'RATE_LIMITED',
            message: '尝试过于频繁，请稍后再试',
            retry_after_sec: 60,
          },
        },
        { 'Retry-After': '60' },
      ),
    )
    vi.stubGlobal('fetch', fetchMock)

    const failure = apiRequest('/auth/login', {
      method: 'POST',
      body: { email: 'member@example.test', password: 'not-a-real-password' },
    })

    const error = await failure.catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 429,
      code: 'RATE_LIMITED',
      retryAfterSec: 60,
      message: '尝试过于频繁，请稍后再试',
    })
    const { init } = callAt(fetchMock)
    expect((init.headers as Record<string, string>)['X-CSRF-Token']).toBe(
      'valid-csrf',
    )
    expect(init.body).toBe(
      JSON.stringify({
        email: 'member@example.test',
        password: 'not-a-real-password',
      }),
    )
  })

  it('falls back to the Retry-After header when the envelope has no retry time', async () => {
    setCsrfToken('valid-csrf')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          429,
          {
            ok: false,
            error: { code: 'RATE_LIMITED', message: '请稍后重试' },
          },
          { 'Retry-After': '120' },
        ),
      ),
    )

    await expect(
      apiRequest('/auth/login', { method: 'POST', body: {} }),
    ).rejects.toMatchObject({ status: 429, retryAfterSec: 120 })
  })

  it('fetches the anonymous CSRF token and uses it on the next write request', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(200, {
          ok: true,
          data: {
            mode: 'anonymous',
            csrf_token: 'anon-csrf-token',
            expires_in_sec: 1800,
          },
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(200, {
          ok: true,
          data: { status: 'totp_required', challenge_token: 'challenge' },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    const csrf = await refreshCsrf()
    expect(csrf.mode).toBe('anonymous')
    expect(getCsrfToken()).toBe('anon-csrf-token')
    expect(callAt(fetchMock, 0).url).toBe('/api/v1/auth/csrf')
    expect(callAt(fetchMock, 0).init.method).toBe('GET')

    const result = await apiRequest<{ status: string }>('/auth/login', {
      method: 'POST',
      body: { email: 'admin@example.test', password: 'a-long-test-password' },
    })
    expect(result.status).toBe('totp_required')
    const { url, init } = callAt(fetchMock, 1)
    expect(url).toBe('/api/v1/auth/login')
    const headers = init.headers as Record<string, string>
    expect(headers['X-CSRF-Token']).toBe('anon-csrf-token')
    expect(headers['Content-Type']).toBe('application/json')
  })

  it('clears the cached CSRF token when the server rejects it', async () => {
    setCsrfToken('stale-csrf-token')
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(403, {
        ok: false,
        error: {
          code: 'CSRF_INVALID',
          message: 'CSRF 令牌无效',
          retry_after_sec: null,
        },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      apiRequest('/auth/logout', { method: 'POST', body: {} }),
    ).rejects.toMatchObject({ status: 403, code: 'CSRF_INVALID' })
    expect(getCsrfToken()).toBeNull()
  })

  it('maps a network failure to a stable ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))

    await expect(apiRequest('/me')).rejects.toMatchObject({
      status: 0,
      code: 'NETWORK_ERROR',
    })
  })
})
