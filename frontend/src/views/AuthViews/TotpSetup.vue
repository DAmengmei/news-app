<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError } from '../../api/client'
import type { TotpSetupResult } from '../../api/auth'
import { useAuthStore } from '../../stores/auth'

const auth = useAuthStore()
const router = useRouter()

const stage = ref<'password' | 'verify' | 'codes'>('password')
const currentPassword = ref('')
const confirmCode = ref('')
const setupResult = ref<TotpSetupResult | null>(null)
const recoveryCodes = ref<string[]>([])
const savedConfirmed = ref(false)
const errorMessage = ref('')
const busy = ref(false)
const loggingOut = ref(false)

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 && error.retryAfterSec && error.retryAfterSec > 0) {
      return `${error.message}（请在约 ${error.retryAfterSec} 秒后重试）`
    }
    return error.message
  }
  return '请求失败，请稍后重试'
}

async function beginSetup(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  busy.value = true
  try {
    setupResult.value = await auth.setupTotp(currentPassword.value)
    currentPassword.value = ''
    stage.value = 'verify'
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

async function confirmSetup(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  busy.value = true
  try {
    const result = await auth.confirmTotp(confirmCode.value.trim())
    confirmCode.value = ''
    recoveryCodes.value = result.recovery_codes
    savedConfirmed.value = false
    stage.value = 'codes'
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

function backToPasswordStep(): void {
  stage.value = 'password'
  confirmCode.value = ''
  setupResult.value = null
  errorMessage.value = ''
}

async function signOut(): Promise<void> {
  if (loggingOut.value) {
    return
  }
  loggingOut.value = true
  try {
    await auth.logout()
  } catch {
    // 会话可能已因绑定确认而撤销；无论服务端结果如何，都回到登录页。
  } finally {
    loggingOut.value = false
    await router.replace('/login')
  }
}

async function goToLogin(): Promise<void> {
  await router.replace('/login')
}
</script>

<template>
  <main class="jw-page">
    <section class="jw-card jw-auth-card totp-card" aria-labelledby="totp-title">
      <p class="jw-brand-eyebrow">今日经纬 · 管理员安全</p>
      <h1 id="totp-title" class="totp-title">管理员二次验证绑定</h1>

      <ul class="setup-steps" aria-label="绑定步骤">
        <li :class="{ current: stage === 'password', done: stage !== 'password' }">
          <span aria-hidden="true">1</span>确认当前密码
        </li>
        <li :class="{ current: stage === 'verify', done: stage === 'codes' }">
          <span aria-hidden="true">2</span>添加验证器并输入动态码
        </li>
        <li :class="{ current: stage === 'codes' }">
          <span aria-hidden="true">3</span>保存一次性恢复码
        </li>
      </ul>

      <template v-if="stage === 'password'">
        <p class="jw-muted">
          首位管理员首次登录后，必须完成验证器绑定才能进入管理功能。
        </p>
        <form novalidate @submit.prevent="beginSetup">
          <div class="jw-field">
            <label for="totp-current-password">当前密码</label>
            <input
              id="totp-current-password"
              v-model="currentPassword"
              class="jw-input"
              type="password"
              name="current_password"
              autocomplete="current-password"
              maxlength="512"
              required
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
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在生成绑定信息…' : '继续，生成绑定密钥' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="busy || loggingOut"
              @click="signOut"
            >
              退出登录
            </button>
          </div>
        </form>
      </template>

      <template v-else-if="stage === 'verify' && setupResult">
        <p class="jw-muted">
          请在你的身份验证器应用中添加以下密钥（或手动输入密钥），然后输入应用显示的
          6 位动态码。密钥仅用于本次绑定，请勿转发给他人。
        </p>

        <div class="secret-panel">
          <p class="secret-label">手动输入密钥</p>
          <code class="secret-value jw-mono" data-testid="totp-secret">
            {{ setupResult.manual_entry_key || setupResult.secret }}
          </code>
          <p class="secret-label">验证器 URI</p>
          <code class="secret-uri jw-mono" data-testid="otpauth-uri">
            {{ setupResult.otpauth_uri }}
          </code>
        </div>

        <form novalidate @submit.prevent="confirmSetup">
          <div class="jw-field">
            <label for="totp-confirm-code">6 位动态验证码</label>
            <input
              id="totp-confirm-code"
              v-model="confirmCode"
              class="jw-input jw-mono"
              type="text"
              name="totp_code"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="6"
              placeholder="000000"
              required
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
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在确认…' : '确认并启用二次验证' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="busy"
              @click="backToPasswordStep"
            >
              重新生成密钥
            </button>
          </div>
        </form>
      </template>

      <template v-else-if="stage === 'codes'">
        <p class="codes-warning" role="alert">
          恢复码仅显示一次。请立即离线保存；每个恢复码只能使用一次。离开本页后将无法再次查看。
        </p>

        <ul class="recovery-codes" aria-label="一次性恢复码">
          <li v-for="code in recoveryCodes" :key="code">
            <code class="jw-mono">{{ code }}</code>
          </li>
        </ul>

        <label class="jw-checkbox-row">
          <input v-model="savedConfirmed" type="checkbox" />
          <span>我已妥善保存全部恢复码</span>
        </label>

        <p class="jw-hint">
          二次验证已启用，当前会话已被撤销。请使用邮箱、密码与新的动态验证码重新登录。
        </p>

        <div class="jw-actions-row">
          <button
            class="jw-btn jw-btn-primary"
            type="button"
            :disabled="!savedConfirmed"
            @click="goToLogin"
          >
            重新登录
          </button>
        </div>
      </template>

      <p v-else class="jw-error" role="alert">未找到绑定信息，请重新开始。</p>
    </section>
  </main>
</template>

<style scoped>
.totp-card {
  width: min(100%, 620px);
}

.totp-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(1.75rem, 5vw, 2.3rem);
  letter-spacing: 0.03em;
}

.setup-steps {
  display: grid;
  gap: 8px;
  margin: 20px 0 24px;
  padding: 0;
  list-style: none;
  color: var(--jw-muted);
  font-size: 0.9rem;
}

.setup-steps li {
  display: flex;
  align-items: center;
  gap: 10px;
}

.setup-steps li span {
  display: inline-grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex: 0 0 auto;
  border-radius: 50%;
  border: 1px solid var(--jw-line);
  font-weight: 700;
}

.setup-steps li.current {
  color: var(--jw-ink-strong);
  font-weight: 700;
}

.setup-steps li.current span {
  background: var(--jw-brand);
  border-color: var(--jw-brand);
  color: #fff;
}

.setup-steps li.done span {
  background: var(--jw-brand-soft);
  border-color: var(--jw-brand);
  color: var(--jw-brand);
}

.secret-panel {
  margin: 18px 0 4px;
  padding: 16px;
  border: 1px solid var(--jw-line);
  border-radius: var(--jw-radius-md);
  background: var(--jw-paper-muted);
}

.secret-label {
  margin: 0 0 6px;
  color: var(--jw-muted);
  font-size: 0.82rem;
  font-weight: 700;
}

.secret-value,
.secret-uri {
  display: block;
  margin-bottom: 14px;
  color: var(--jw-ink-strong);
  font-size: 0.95rem;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.secret-value {
  font-size: 1.05rem;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.codes-warning {
  margin: 18px 0 0;
  padding: 11px 14px;
  border-left: 3px solid var(--jw-accent);
  border-radius: 8px;
  background: var(--jw-accent-soft);
  color: var(--jw-ink-strong);
  font-size: 0.92rem;
}

.recovery-codes {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin: 18px 0 8px;
  padding: 0;
  list-style: none;
}

.recovery-codes li {
  padding: 10px 12px;
  border: 1px dashed var(--jw-line);
  border-radius: var(--jw-radius-sm);
  background: var(--jw-paper-muted);
  text-align: center;
}

.recovery-codes code {
  color: var(--jw-ink-strong);
  font-weight: 700;
  letter-spacing: 0.06em;
}

@media (max-width: 420px) {
  .recovery-codes {
    grid-template-columns: 1fr;
  }
}
</style>
