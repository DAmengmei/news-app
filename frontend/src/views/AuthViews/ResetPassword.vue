<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  confirmPasswordReset,
  verifyPasswordReset,
  type PasswordResetState,
} from '../../api/auth'
import { ApiError } from '../../api/client'
import PasswordField from '../../components/common/PasswordField.vue'
import { useAuthStore } from '../../stores/auth'

type PageState = 'loading' | 'valid' | 'invalid' | 'success'

const route = useRoute()
const auth = useAuthStore()

const token = computed(() => {
  const raw = route.query.token
  return typeof raw === 'string' ? raw : ''
})
const state = ref<PageState>('loading')
const resetState = ref<PasswordResetState | null>(null)
const newPassword = ref('')
const newPasswordConfirm = ref('')
const busy = ref(false)
const errorMessage = ref('')
const successMessage = ref('')

const invalidMessage = computed(() => {
  switch (resetState.value?.state) {
    case 'expired':
      return '该重置链接已过期，请重新申请。'
    case 'used':
      return '该重置链接已经使用过，请重新申请。'
    case 'replaced':
      return '该重置链接已被新的申请替代，请重新申请。'
    default:
      return '该重置链接无效或已失效，请重新申请。'
  }
})

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message
  }
  return '请求失败，请稍后重试'
}

async function checkToken(): Promise<void> {
  state.value = 'loading'
  errorMessage.value = ''
  if (!token.value) {
    resetState.value = { valid: false, state: 'invalid', expires_in_sec: 0 }
    state.value = 'invalid'
    return
  }
  try {
    const result = await verifyPasswordReset(token.value)
    resetState.value = result
    state.value = result.valid ? 'valid' : 'invalid'
  } catch (error) {
    errorMessage.value = errorText(error)
    resetState.value = { valid: false, state: 'invalid', expires_in_sec: 0 }
    state.value = 'invalid'
  }
}

async function submit(): Promise<void> {
  if (busy.value) {
    return
  }
  errorMessage.value = ''
  if (newPassword.value !== newPasswordConfirm.value) {
    errorMessage.value = '两次输入的新密码不一致'
    return
  }
  busy.value = true
  try {
    const result = await confirmPasswordReset(
      token.value,
      newPassword.value,
      newPasswordConfirm.value,
    )
    successMessage.value = result.message
    newPassword.value = ''
    newPasswordConfirm.value = ''
    // 重置成功后服务端撤销该账号全部旧会话；清理本页的登录态缓存。
    auth.clearLocalSession()
    state.value = 'success'
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void checkToken()
})
</script>

<template>
  <main class="jw-page">
    <section class="jw-card jw-auth-card" aria-labelledby="reset-title">
      <p class="jw-brand-eyebrow">今日经纬 · 账号恢复</p>
      <h1 id="reset-title" class="reset-title">重置密码</h1>

      <p v-if="state === 'loading'" class="reset-loading" role="status" aria-live="polite">
        正在验证重置链接…
      </p>

      <template v-else-if="state === 'valid'">
        <p class="jw-muted reset-lead">
          链接有效。请设置一个 15～128 个字符的新密码；设置成功后需要重新登录并重新确认通知设备。打开本页不会修改密码，只有提交表单才会消费该链接。
        </p>
        <form novalidate @submit.prevent="submit">
          <PasswordField
            id="reset-new-password"
            v-model="newPassword"
            label="新密码"
            autocomplete="new-password"
            :maxlength="128"
            hint="15～128 个字符，可粘贴；不能是常见泄露密码或包含邮箱账号。"
            required
          />
          <PasswordField
            id="reset-new-password-confirm"
            v-model="newPasswordConfirm"
            label="确认新密码"
            autocomplete="new-password"
            :maxlength="128"
            required
          />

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
              {{ busy ? '正在重置密码…' : '确认重置密码' }}
            </button>
          </div>
        </form>
        <p class="jw-hint">
          重置成功后旧会话与推送绑定会被撤销，原有的收藏、关注和阅读记录不会被清除。
        </p>
      </template>

      <template v-else-if="state === 'invalid'">
        <p class="reset-invalid" role="alert">{{ invalidMessage }}</p>
        <p v-if="errorMessage" class="jw-error" role="alert">{{ errorMessage }}</p>
        <div class="jw-actions-row">
          <RouterLink class="jw-btn jw-btn-primary" to="/forgot-password">
            重新申请重置
          </RouterLink>
          <RouterLink class="jw-btn jw-btn-ghost" to="/login">
            返回登录
          </RouterLink>
        </div>
      </template>

      <template v-else>
        <p class="reset-notice" role="status" aria-live="polite">
          {{ successMessage }}
        </p>
        <p class="jw-hint">
          请使用新密码重新登录。原有收藏、关注与阅读记录会保留；请重新确认通知设备。
        </p>
        <div class="jw-actions-row">
          <RouterLink class="jw-btn jw-btn-primary" to="/login">
            前往登录
          </RouterLink>
        </div>
      </template>
    </section>
  </main>
</template>

<style scoped>
.reset-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(1.9rem, 5vw, 2.5rem);
  letter-spacing: 0.04em;
}

.reset-lead {
  margin: 14px 0 0;
  line-height: 1.8;
}

.reset-loading {
  margin: 20px 0 0;
  color: var(--jw-muted);
}

.reset-invalid {
  margin: 18px 0 0;
  padding: 11px 14px;
  border-left: 3px solid var(--jw-warn);
  border-radius: 8px;
  background: var(--jw-accent-soft);
  color: var(--jw-ink-strong);
}

.reset-notice {
  margin: 18px 0 0;
  padding: 11px 14px;
  border-left: 3px solid var(--jw-brand);
  border-radius: 8px;
  background: var(--jw-brand-soft);
  color: var(--jw-ink-strong);
}
</style>
