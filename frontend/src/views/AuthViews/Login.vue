<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import type { UserPublic } from '../../api/auth'
import { ApiError } from '../../api/client'
import { safeNextPath } from '../../router/next'
import { useAuthStore } from '../../stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const step = ref<'password' | 'totp'>('password')
const email = ref('')
const password = ref('')
const keepLoggedIn = ref(false)
const deviceName = ref('')
const totpCode = ref('')
const errorMessage = ref('')
const busy = ref(false)

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 && error.retryAfterSec && error.retryAfterSec > 0) {
      return `${error.message}（请在约 ${error.retryAfterSec} 秒后重试）`
    }
    return error.message
  }
  return '请求失败，请稍后重试'
}

function deviceType(): 'desktop_web' | 'mobile_web' {
  return window.innerWidth <= 740 ? 'mobile_web' : 'desktop_web'
}

async function goAfterLogin(user: UserPublic | null | undefined): Promise<void> {
  if (user?.role === 'member' && user.onboarding_completed === false) {
    await router.replace({
      name: 'register',
      query: { next: safeNextPath(route.query.next) },
    })
    return
  }
  await router.replace(safeNextPath(route.query.next))
}

async function submitPassword(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  busy.value = true
  try {
    const result = await auth.login({
      email: email.value.trim(),
      password: password.value,
      keep_logged_in: keepLoggedIn.value,
      device_name: deviceName.value.trim() || undefined,
      device_type: deviceType(),
    })
    if (result.status === 'totp_required') {
      password.value = ''
      totpCode.value = ''
      step.value = 'totp'
      return
    }
    password.value = ''
    if (result.status === 'totp_setup_required') {
      await router.replace('/totp-setup')
      return
    }
    await goAfterLogin(result.user)
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

async function submitTotp(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  if (!auth.challengeToken) {
    step.value = 'password'
    errorMessage.value = '二次验证已失效，请重新输入邮箱和密码'
    return
  }
  busy.value = true
  try {
    const result = await auth.verifyTotp(totpCode.value.trim())
    totpCode.value = ''
    if (result.status !== 'authenticated') {
      errorMessage.value = '登录状态未完成，请重新登录'
      step.value = 'password'
      return
    }
    await goAfterLogin(result.user)
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

function backToPassword(): void {
  step.value = 'password'
  totpCode.value = ''
  errorMessage.value = ''
}
</script>

<template>
  <main class="jw-page">
    <section class="jw-card jw-auth-card" aria-labelledby="login-title">
      <p class="jw-brand-eyebrow">今日经纬 · 成员入口</p>
      <h1 id="login-title" class="login-title">成员登录</h1>

      <template v-if="step === 'password'">
        <p class="jw-muted login-lead">
          使用受邀注册的邮箱与密码登录。管理员随后还需完成二次验证。
        </p>

        <form novalidate @submit.prevent="submitPassword">
          <div class="jw-field">
            <label for="login-email">邮箱</label>
            <input
              id="login-email"
              v-model="email"
              class="jw-input"
              type="email"
              name="email"
              autocomplete="username"
              inputmode="email"
              maxlength="254"
              required
            />
          </div>

          <div class="jw-field">
            <label for="login-password">密码</label>
            <input
              id="login-password"
              v-model="password"
              class="jw-input"
              type="password"
              name="password"
              autocomplete="current-password"
              maxlength="512"
              required
            />
          </div>
          <p class="login-forgot-link">
            <RouterLink class="jw-inline-link" to="/forgot-password">
              忘记密码？
            </RouterLink>
          </p>

          <label class="jw-checkbox-row">
            <input v-model="keepLoggedIn" type="checkbox" />
            <span>保持登录（此设备最长 30 天）</span>
          </label>

          <div class="jw-field">
            <label for="login-device-name">设备名称（可选）</label>
            <input
              id="login-device-name"
              v-model="deviceName"
              class="jw-input"
              type="text"
              name="device_name"
              autocomplete="off"
              maxlength="120"
              placeholder="例如：家用电脑"
            />
          </div>

          <p
            v-if="errorMessage"
            class="jw-error"
            role="alert"
            aria-live="assertive"
          >
            {{ errorMessage }}
          </p>

          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary jw-btn-block"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在登录…' : '登录' }}
            </button>
          </div>
        </form>

        <hr class="jw-divider" />

        <p class="jw-hint">
          还没有账号？
          <RouterLink class="jw-inline-link" to="/register">
            使用邀请码注册
          </RouterLink>
        </p>
        <p class="jw-hint">
          <RouterLink class="jw-inline-link" to="/welcome">返回欢迎页</RouterLink>
        </p>
      </template>

      <template v-else>
        <h2 class="login-step-title">管理员二次验证</h2>
        <p class="jw-muted login-lead">
          请输入身份验证器中的 6 位动态验证码，或使用一枚尚未用过的恢复码。
        </p>

        <form novalidate @submit.prevent="submitTotp">
          <div class="jw-field">
            <label for="login-totp-code">验证码或恢复码</label>
            <input
              id="login-totp-code"
              v-model="totpCode"
              class="jw-input jw-mono"
              type="text"
              name="totp_or_recovery_code"
              autocomplete="one-time-code"
              autocapitalize="characters"
              spellcheck="false"
              maxlength="64"
              required
            />
          </div>

          <p class="jw-hint">
            恢复码不区分大小写，但每枚仅可使用一次。验证码每 30 秒更新。
          </p>

          <p
            v-if="errorMessage"
            class="jw-error"
            role="alert"
            aria-live="assertive"
          >
            {{ errorMessage }}
          </p>

          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在验证…' : '验证并登录' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="busy"
              @click="backToPassword"
            >
              返回密码登录
            </button>
          </div>
        </form>
      </template>
    </section>
  </main>
</template>

<style scoped>
.login-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(1.9rem, 5vw, 2.5rem);
  letter-spacing: 0.04em;
}

.login-lead {
  margin: 14px 0 0;
  line-height: 1.8;
}

.login-step-title {
  margin: 6px 0 0;
  font-size: clamp(1.35rem, 4vw, 1.75rem);
}

.login-forgot-link {
  margin: 8px 0 0;
  text-align: right;
  font-size: 0.86rem;
}
</style>
