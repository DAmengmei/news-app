<script setup lang="ts">
import { ref } from 'vue'

import { forgotPassword } from '../../api/auth'
import { ApiError } from '../../api/client'

const email = ref('')
const busy = ref(false)
const errorMessage = ref('')
const successMessage = ref('')

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 && error.retryAfterSec && error.retryAfterSec > 0) {
      return `${error.message}（请在约 ${error.retryAfterSec} 秒后重试）`
    }
    return error.message
  }
  return '请求失败，请稍后重试'
}

async function submit(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  successMessage.value = ''
  if (!email.value.trim()) {
    errorMessage.value = '请输入注册邮箱'
    return
  }
  busy.value = true
  try {
    const result = await forgotPassword(email.value.trim())
    successMessage.value = result.message
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="jw-page">
    <section class="jw-card jw-auth-card" aria-labelledby="forgot-title">
      <p class="jw-brand-eyebrow">今日经纬 · 账号恢复</p>
      <h1 id="forgot-title" class="forgot-title">找回密码</h1>
      <p class="jw-muted forgot-lead">
        输入注册邮箱，我们会向可用账号发送一封 15 分钟内有效、仅可使用一次的重置链接邮件。为保护成员隐私，无论邮箱是否存在，页面提示一致。
      </p>

      <form v-if="!successMessage" novalidate @submit.prevent="submit">
        <div class="jw-field">
          <label for="forgot-email">邮箱</label>
          <input
            id="forgot-email"
            v-model="email"
            class="jw-input"
            type="email"
            name="email"
            autocomplete="email"
            inputmode="email"
            maxlength="254"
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
            class="jw-btn jw-btn-primary jw-btn-block"
            type="submit"
            :disabled="busy"
          >
            {{ busy ? '正在提交申请…' : '发送重置邮件' }}
          </button>
        </div>
      </form>

      <p v-if="successMessage" class="forgot-notice" role="status" aria-live="polite">
        {{ successMessage }}
      </p>

      <hr class="jw-divider" />
      <p class="jw-hint">
        <RouterLink class="jw-inline-link" to="/login">返回登录</RouterLink>
        · 还没有账号？<RouterLink class="jw-inline-link" to="/register">使用邀请码注册</RouterLink>
      </p>
    </section>
  </main>
</template>

<style scoped>
.forgot-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(1.9rem, 5vw, 2.5rem);
  letter-spacing: 0.04em;
}

.forgot-lead {
  margin: 14px 0 0;
  line-height: 1.8;
}

.forgot-notice {
  margin: 16px 0 0;
  padding: 11px 14px;
  border-left: 3px solid var(--jw-brand);
  border-radius: 8px;
  background: var(--jw-brand-soft);
  color: var(--jw-ink-strong);
}
</style>
