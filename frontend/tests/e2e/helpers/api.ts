import {
  request,
  type APIRequestContext,
  type APIResponse,
} from '@playwright/test'

import {
  ADMIN_EMAIL,
  ADMIN_PASSWORD,
  readAdminTotpSecret,
  totpCode,
  writeAdminTotpSecret,
} from './totp'

const BASE_URL = process.env.E2E_BASE_URL ?? 'https://localhost:8443'

interface Envelope<T> {
  ok: boolean
  data?: T
  error?: { code?: string; message?: string }
}

interface MailItem {
  to: string
  subject: string
  body: string
  category: string
}

interface LoginData {
  status: 'authenticated' | 'totp_required' | 'totp_setup_required'
  challenge_token?: string
  csrf_token?: string
}

export async function newApiContext(): Promise<APIRequestContext> {
  return await request.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
  })
}

async function unwrap<T>(response: APIResponse): Promise<T> {
  const payload = (await response.json()) as Envelope<T>
  if (!response.ok() || !payload.ok || payload.data === undefined) {
    throw new Error(
      `API ${response.status()} ${response.url()}: ${payload.error?.code ?? 'unknown'} ${payload.error?.message ?? ''}`,
    )
  }
  return payload.data
}

async function getAnonCsrf(api: APIRequestContext): Promise<string> {
  const response = await api.get('/api/v1/auth/csrf')
  const data = await unwrap<{ mode: string; csrf_token: string }>(response)
  if (data.mode !== 'anonymous') {
    throw new Error(`expected anonymous CSRF mode, got ${data.mode}`)
  }
  return data.csrf_token
}

async function latestMail(
  api: APIRequestContext,
  options: { to: string; category?: string },
): Promise<MailItem | null> {
  const params: Record<string, string> = { to: options.to }
  if (options.category) {
    params.category = options.category
  }
  const response = await api.get('/api/v1/test/mailbox', { params })
  const data = await unwrap<{ items: MailItem[] }>(response)
  return data.items.length > 0 ? data.items[data.items.length - 1] : null
}

export function extractOtp(body: string): string {
  const match = body.match(/验证码：(\d{6})/)
  if (!match) {
    throw new Error(`OTP not found in mail body: ${body}`)
  }
  return match[1]
}

export function extractResetToken(body: string): string {
  const match = body.match(/reset-password\?token=([A-Za-z0-9_\-]+)/)
  if (!match) {
    throw new Error(`reset token not found in mail body: ${body}`)
  }
  return match[1]
}

async function adminPasswordLogin(
  api: APIRequestContext,
  csrf: string,
): Promise<LoginData> {
  const response = await api.post('/api/v1/auth/login', {
    data: {
      email: ADMIN_EMAIL,
      password: ADMIN_PASSWORD,
      keep_logged_in: false,
      device_name: 'e2e-api-setup',
      device_type: 'desktop_web',
    },
    headers: { 'X-CSRF-Token': csrf },
  })
  return await unwrap<LoginData>(response)
}

export async function openAdminApi(): Promise<{
  api: APIRequestContext
  csrfToken: string
}> {
  const api = await newApiContext()
  try {
    let csrf = await getAnonCsrf(api)
    let loginData = await adminPasswordLogin(api, csrf)
    let secret = readAdminTotpSecret()

    if (loginData.status === 'totp_setup_required') {
      const sessionCsrf = loginData.csrf_token
      if (!sessionCsrf) {
        throw new Error('admin TOTP setup login returned no session CSRF token')
      }
      const setup = await unwrap<{ secret: string }>(
        await api.post('/api/v1/me/totp/setup', {
          data: { current_password: ADMIN_PASSWORD },
          headers: { 'X-CSRF-Token': sessionCsrf },
        }),
      )
      await unwrap<unknown>(
        await api.post('/api/v1/me/totp/confirm', {
          data: { totp_code: totpCode(setup.secret) },
          headers: { 'X-CSRF-Token': sessionCsrf },
        }),
      )
      secret = setup.secret
      writeAdminTotpSecret(secret)
      csrf = await getAnonCsrf(api)
      loginData = await adminPasswordLogin(api, csrf)
    }

    if (loginData.status !== 'totp_required') {
      throw new Error(`unexpected admin login status: ${loginData.status}`)
    }
    if (!secret) {
      throw new Error(
        '管理员已绑定 TOTP 但缺少 e2e 共享密钥文件；请先运行登录 E2E（login.spec.ts）或完整 E2E 套件。',
      )
    }
    const challenge = loginData.challenge_token
    if (!challenge) {
      throw new Error('admin TOTP login returned no challenge token')
    }
    const signedIn = await unwrap<{ csrf_token: string }>(
      await api.post('/api/v1/auth/login/totp', {
        data: {
          challenge_token: challenge,
          totp_or_recovery_code: totpCode(secret),
          device_name: 'e2e-api-admin',
          device_type: 'desktop_web',
        },
        headers: { 'X-CSRF-Token': csrf },
      }),
    )
    return { api, csrfToken: signedIn.csrf_token }
  } catch (error) {
    await api.dispose()
    throw error
  }
}

/** 管理员生成一份邀请码（通过真实 admin API，仅用于 E2E 数据准备）。 */
export async function createInviteThroughAdminApi(note: string): Promise<string> {
  const { api, csrfToken } = await openAdminApi()
  try {
    const data = await unwrap<{ invite: { code?: string } }>(
      await api.post('/api/v1/admin/invites', {
        data: { note },
        headers: { 'X-CSRF-Token': csrfToken },
      }),
    )
    if (!data.invite.code) {
      throw new Error('admin invite creation returned no plaintext code')
    }
    return data.invite.code
  } finally {
    await api.dispose()
  }
}

/** 通过真实注册 API 准备一个已完成引导的活跃成员（用于找回密码 E2E 数据准备）。 */
export async function registerMemberViaApi(options: {
  inviteCode: string
  email: string
  password: string
  completeOnboarding?: boolean
}): Promise<void> {
  const api = await newApiContext()
  try {
    const csrf = await getAnonCsrf(api)
    await unwrap<unknown>(
      await api.post('/api/v1/auth/register/start', {
        data: {
          invite_code: options.inviteCode,
          email: options.email,
          accepted_terms: true,
        },
        headers: { 'X-CSRF-Token': csrf },
      }),
    )
    const otpMail = await latestMail(api, {
      to: options.email,
      category: 'email_otp',
    })
    if (!otpMail) {
      throw new Error('registration OTP mail was not captured')
    }
    const verified = await unwrap<{ register_ticket: string }>(
      await api.post('/api/v1/auth/register/verify', {
        data: { email: options.email, otp_code: extractOtp(otpMail.body) },
        headers: { 'X-CSRF-Token': csrf },
      }),
    )
    const completed = await unwrap<{ csrf_token: string }>(
      await api.post('/api/v1/auth/register/complete', {
        data: {
          invite_code: options.inviteCode,
          register_ticket: verified.register_ticket,
          password: options.password,
          password_confirm: options.password,
          device_name: 'e2e-api-member',
          device_type: 'desktop_web',
        },
        headers: { 'X-CSRF-Token': csrf },
      }),
    )
    if (options.completeOnboarding === false) {
      return
    }
    await unwrap<unknown>(
      await api.post('/api/v1/me/onboarding/complete', {
        data: {},
        headers: { 'X-CSRF-Token': completed.csrf_token },
      }),
    )
  } finally {
    await api.dispose()
  }
}

export async function ensureAdminTotpReady(): Promise<void> {
  const { api } = await openAdminApi()
  await api.dispose()
}

export async function fetchLatestMail(
  api: APIRequestContext,
  options: { to: string; category?: string },
): Promise<MailItem | null> {
  return await latestMail(api, options)
}
