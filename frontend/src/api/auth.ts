import { apiRequest } from './client'

export interface UserPublic {
  id: number
  email: string
  role: 'member' | 'admin'
  status: 'active' | 'suspended'
  totp_enabled: boolean
  onboarding_completed: boolean
  preferences?: {
    timezone: string
    version: number
    primary_channel: string
    slot_morning_enabled: boolean
    slot_noon_enabled: boolean
    slot_evening_enabled: boolean
    only_followed_mode: boolean
    ui_lang: string
  }
}

export interface LoginPayload {
  email: string
  password: string
  keep_logged_in: boolean
  device_name?: string
  device_type?: 'desktop_web' | 'mobile_web' | 'ios_pwa' | 'android_pwa'
}

export interface TotpLoginPayload {
  challenge_token: string
  totp_or_recovery_code: string
  device_name?: string
  device_type?: 'desktop_web' | 'mobile_web' | 'ios_pwa' | 'android_pwa'
}

export interface LoginResult {
  status: 'authenticated' | 'totp_required' | 'totp_setup_required'
  user?: UserPublic
  csrf_token?: string
  keep_logged_in?: boolean
  expires_at?: string
  challenge_token?: string
  expires_in_sec?: number
}

export interface TotpSetupResult {
  secret: string
  otpauth_uri: string
  manual_entry_key?: string
}

export interface TotpConfirmResult {
  recovery_codes: string[]
  message: string
}

export function fetchMe(): Promise<UserPublic> {
  return apiRequest<UserPublic>('/me')
}

export function login(payload: LoginPayload): Promise<LoginResult> {
  return apiRequest<LoginResult>('/auth/login', { method: 'POST', body: payload })
}

export function loginWithTotp(payload: TotpLoginPayload): Promise<LoginResult> {
  return apiRequest<LoginResult>('/auth/login/totp', { method: 'POST', body: payload })
}

export function logout(): Promise<{ logged_out: boolean }> {
  return apiRequest<{ logged_out: boolean }>('/auth/logout', { method: 'POST', body: {} })
}

export function setupTotp(currentPassword: string): Promise<TotpSetupResult> {
  return apiRequest<TotpSetupResult>('/me/totp/setup', {
    method: 'POST',
    body: { current_password: currentPassword },
  })
}

export function confirmTotp(totpCode: string): Promise<TotpConfirmResult> {
  return apiRequest<TotpConfirmResult>('/me/totp/confirm', {
    method: 'POST',
    body: { totp_code: totpCode },
  })
}

export function regenerateRecoveryCodes(
  currentPassword: string,
  totpCode: string,
): Promise<{ recovery_codes: string[] }> {
  return apiRequest<{ recovery_codes: string[] }>('/me/totp/recovery-codes/regenerate', {
    method: 'POST',
    body: { current_password: currentPassword, totp_code: totpCode },
  })
}
