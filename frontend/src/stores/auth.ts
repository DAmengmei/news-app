import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  completeRegistration as apiCompleteRegistration,
  confirmTotp as apiConfirmTotp,
  fetchMe,
  login as apiLogin,
  loginWithTotp as apiLoginWithTotp,
  logout as apiLogout,
  setupTotp as apiSetupTotp,
  type LoginPayload,
  type LoginResult,
  type RegisterCompletePayload,
  type TotpConfirmResult,
  type TotpSetupResult,
  type UserPublic,
} from '../api/auth'
import { ApiError, refreshCsrf, setCsrfToken } from '../api/client'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<UserPublic | null>(null)
  const csrfToken = ref<string | null>(null)
  const challengeToken = ref<string | null>(null)
  const initialized = ref(false)
  const loading = ref(false)
  const pendingDevice = ref<{
    device_name?: string
    device_type?: 'desktop_web' | 'mobile_web' | 'ios_pwa' | 'android_pwa'
  }>({})

  const isAuthenticated = computed(() => user.value !== null)
  const isAdmin = computed(() => user.value?.role === 'admin')
  const totpEnabled = computed(() => user.value?.totp_enabled === true)
  const adminNeedsSetup = computed(() => isAdmin.value && !totpEnabled.value)

  function applyCsrfToken(token: string | undefined): void {
    if (token) {
      csrfToken.value = token
      setCsrfToken(token)
    }
  }

  async function bootstrap(force = false): Promise<void> {
    if (initialized.value && !force) {
      return
    }
    loading.value = true
    try {
      const csrf = await refreshCsrf()
      csrfToken.value = csrf.csrf_token
      if (csrf.mode === 'session') {
        try {
          user.value = await fetchMe()
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            user.value = null
          } else {
            throw error
          }
        }
      } else {
        user.value = null
        challengeToken.value = null
      }
    } catch {
      user.value = null
    } finally {
      initialized.value = true
      loading.value = false
    }
  }

  async function login(payload: LoginPayload): Promise<LoginResult> {
    loading.value = true
    try {
      const result = await apiLogin(payload)
      applyCsrfToken(result.csrf_token)
      if (result.status === 'totp_required') {
        challengeToken.value = result.challenge_token ?? null
        pendingDevice.value = {
          device_name: payload.device_name,
          device_type: payload.device_type,
        }
        user.value = null
      } else {
        user.value = result.user ?? null
        challengeToken.value = null
        pendingDevice.value = {}
      }
      return result
    } finally {
      loading.value = false
    }
  }

  async function verifyTotp(code: string): Promise<LoginResult> {
    if (!challengeToken.value) {
      throw new Error('missing_challenge')
    }
    loading.value = true
    try {
      const result = await apiLoginWithTotp({
        challenge_token: challengeToken.value,
        totp_or_recovery_code: code,
        device_name: pendingDevice.value.device_name,
        device_type: pendingDevice.value.device_type ?? 'desktop_web',
      })
      applyCsrfToken(result.csrf_token)
      user.value = result.user ?? null
      challengeToken.value = null
      pendingDevice.value = {}
      return result
    } finally {
      loading.value = false
    }
  }

  async function completeRegistration(
    payload: RegisterCompletePayload,
  ): Promise<LoginResult> {
    loading.value = true
    try {
      const result = await apiCompleteRegistration(payload)
      applyCsrfToken(result.csrf_token)
      user.value = result.user ?? null
      challengeToken.value = null
      pendingDevice.value = {}
      return result
    } finally {
      loading.value = false
    }
  }

  function applyUser(value: UserPublic | null): void {
    user.value = value
  }

  function clearLocalSession(): void {
    user.value = null
    challengeToken.value = null
    pendingDevice.value = {}
    csrfToken.value = null
    setCsrfToken(null)
    initialized.value = false
  }

  async function setupTotp(currentPassword: string): Promise<TotpSetupResult> {
    return apiSetupTotp(currentPassword)
  }

  async function confirmTotp(totpCode: string): Promise<TotpConfirmResult> {
    const result = await apiConfirmTotp(totpCode)
    user.value = null
    challengeToken.value = null
    pendingDevice.value = {}
    csrfToken.value = null
    setCsrfToken(null)
    initialized.value = true
    return result
  }

  async function logout(): Promise<void> {
    try {
      await apiLogout()
    } finally {
      user.value = null
      challengeToken.value = null
      pendingDevice.value = {}
      csrfToken.value = null
      setCsrfToken(null)
      initialized.value = true
    }
  }

  return {
    user,
    csrfToken,
    challengeToken,
    initialized,
    loading,
    isAuthenticated,
    isAdmin,
    totpEnabled,
    adminNeedsSetup,
    bootstrap,
    login,
    verifyTotp,
    completeRegistration,
    applyUser,
    clearLocalSession,
    setupTotp,
    confirmTotp,
    logout,
  }
})
