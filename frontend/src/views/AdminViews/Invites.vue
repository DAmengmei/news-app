<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  createInvite,
  fetchInvites,
  revokeInvite,
  type AdminInvite,
} from '../../api/admin'
import { ApiError } from '../../api/client'

const invites = ref<AdminInvite[]>([])
const loading = ref(false)
const creating = ref(false)
const revokingId = ref<number | null>(null)
const note = ref('')
const errorMessage = ref('')
const noticeMessage = ref('')
const createdInvite = ref<AdminInvite | null>(null)
const createdCode = ref('')

const STATUS_LABELS: Record<AdminInvite['status'], string> = {
  active: '有效',
  redeemed: '已使用',
  revoked: '已撤销',
  expired: '已过期',
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message
  }
  return '请求失败，请稍后重试'
}

function formatDateTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return value
  }
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const result = await fetchInvites()
    invites.value = result.items
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    loading.value = false
  }
}

async function submitCreate(): Promise<void> {
  if (creating.value) {
    return
  }
  errorMessage.value = ''
  noticeMessage.value = ''
  creating.value = true
  try {
    const result = await createInvite(note.value.trim() || null)
    createdInvite.value = result.invite
    createdCode.value = result.invite.code ?? ''
    noticeMessage.value = result.message
    note.value = ''
    try {
      await load()
    } catch (error) {
      errorMessage.value = errorText(error)
    }
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    creating.value = false
  }
}

async function handleRevoke(invite: AdminInvite): Promise<void> {
  if (revokingId.value !== null) {
    return
  }
  errorMessage.value = ''
  noticeMessage.value = ''
  revokingId.value = invite.id
  try {
    await revokeInvite(invite.id)
    noticeMessage.value = '邀请码已撤销'
    if (createdInvite.value?.id === invite.id) {
      createdInvite.value = null
      createdCode.value = ''
    }
    await load()
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    revokingId.value = null
  }
}

async function copyCode(): Promise<void> {
  if (!createdCode.value) {
    return
  }
  try {
    await navigator.clipboard.writeText(createdCode.value)
    noticeMessage.value = '邀请码已复制到剪贴板'
  } catch {
    errorMessage.value = '复制失败，请手动选择邀请码复制'
  }
}

function dismissCode(): void {
  createdInvite.value = null
  createdCode.value = ''
  noticeMessage.value = ''
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="invites" aria-labelledby="invites-title">
    <p class="jw-brand-eyebrow">今日经纬 · 管理员</p>
    <h1 id="invites-title" class="invites-title">邀请管理</h1>
    <p class="invites-lead">
      生成仅显示一次的 48 小时邀请码，邀请亲友加入。邀请码只保存哈希；列表只显示前缀和状态，请妥善转交明文邀请码。
    </p>

    <p
      v-if="errorMessage"
      class="jw-error"
      role="alert"
      aria-live="assertive"
    >
      {{ errorMessage }}
    </p>
    <p
      v-if="noticeMessage"
      class="invites-notice"
      role="status"
      aria-live="polite"
    >
      {{ noticeMessage }}
    </p>

    <div v-if="createdCode" class="created-panel" role="region" aria-label="新邀请码">
      <h2 class="created-title">新邀请码（仅本次显示）</h2>
      <p class="created-warning">
        离开或刷新页面后将无法再次查看。请立即复制并安全发送给受邀人。
      </p>
      <code class="created-code jw-mono" data-testid="invite-code">{{ createdCode }}</code>
      <p v-if="createdInvite?.note" class="created-note">
        备注：{{ createdInvite.note }}
      </p>
      <p class="created-expiry">
        有效期至：{{ createdInvite ? formatDateTime(createdInvite.expires_at) : '' }}
      </p>
      <div class="jw-actions-row">
        <button class="jw-btn jw-btn-primary" type="button" @click="copyCode">
          复制邀请码
        </button>
        <button class="jw-btn jw-btn-ghost" type="button" @click="dismissCode">
          我已保存，关闭
        </button>
      </div>
    </div>

    <form class="create-form jw-card" novalidate @submit.prevent="submitCreate">
      <h2 class="create-title">生成新邀请码</h2>
      <div class="jw-field">
        <label for="invite-note">备注（可选，最多 80 字）</label>
        <input
          id="invite-note"
          v-model="note"
          class="jw-input"
          type="text"
          name="note"
          autocomplete="off"
          maxlength="80"
          placeholder="例如：给表姐"
        />
      </div>
      <div class="jw-actions-row">
        <button
          class="jw-btn jw-btn-primary"
          type="submit"
          :disabled="creating"
        >
          {{ creating ? '正在生成…' : '生成 48 小时邀请码' }}
        </button>
      </div>
    </form>

    <section class="list-section" aria-labelledby="invite-list-title">
      <div class="list-head">
        <h2 id="invite-list-title" class="list-title">邀请码列表</h2>
        <button
          class="jw-btn jw-btn-ghost refresh-button"
          type="button"
          :disabled="loading"
          @click="load"
        >
          {{ loading ? '正在刷新…' : '刷新列表' }}
        </button>
      </div>

      <p v-if="loading && invites.length === 0" role="status" class="invites-loading">
        正在加载邀请码…
      </p>
      <p v-else-if="invites.length === 0" class="jw-muted invites-empty">
        还没有邀请码。生成一个邀请码后，这里会显示前缀与状态。
      </p>
      <ul v-else class="invite-list">
        <li v-for="invite in invites" :key="invite.id" class="invite-item">
          <div class="invite-main">
            <code class="invite-prefix jw-mono">{{ invite.code_prefix }}…</code>
            <span class="invite-status" :data-status="invite.status">
              {{ STATUS_LABELS[invite.status] }}
            </span>
          </div>
          <p class="invite-meta">
            备注：{{ invite.note || '—' }}
            · 有效期至：{{ formatDateTime(invite.expires_at) }}
          </p>
          <p v-if="invite.redeemed_at" class="invite-meta">
            使用时间：{{ formatDateTime(invite.redeemed_at) }}
          </p>
          <div v-if="invite.status === 'active'" class="jw-actions-row">
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="revokingId === invite.id"
              @click="handleRevoke(invite)"
            >
              {{ revokingId === invite.id ? '正在撤销…' : '撤销邀请码' }}
            </button>
          </div>
        </li>
      </ul>
    </section>
  </section>
</template>

<style scoped>
.invites-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(2rem, 6vw, 2.8rem);
  letter-spacing: 0.04em;
}

.invites-lead {
  max-width: 62em;
  margin: 14px 0 0;
  color: var(--jw-muted);
  line-height: 1.85;
}

.invites-notice {
  margin: 16px 0 0;
  padding: 10px 14px;
  border-left: 3px solid var(--jw-brand);
  border-radius: 8px;
  background: var(--jw-brand-soft);
  color: var(--jw-ink-strong);
}

.created-panel {
  margin-top: 22px;
  padding: clamp(18px, 3vw, 26px);
  border: 2px solid var(--jw-accent);
  border-radius: var(--jw-radius-lg);
  background: var(--jw-paper);
}

.created-title {
  margin: 0;
  font-size: 1.2rem;
}

.created-warning {
  margin: 8px 0 14px;
  color: var(--jw-warn);
  font-size: 0.9rem;
  line-height: 1.7;
}

.created-code {
  display: block;
  padding: 14px 16px;
  border-radius: var(--jw-radius-sm);
  background: var(--jw-paper-muted);
  color: var(--jw-ink-strong);
  font-size: clamp(1.15rem, 3.6vw, 1.5rem);
  font-weight: 700;
  letter-spacing: 0.1em;
  overflow-wrap: anywhere;
  text-align: center;
}

.created-note,
.created-expiry {
  margin: 10px 0 0;
  color: var(--jw-muted);
  font-size: 0.88rem;
}

.create-form {
  margin-top: 24px;
  padding: clamp(18px, 3vw, 26px);
}

.create-title,
.list-title {
  margin: 0;
  font-size: 1.16rem;
}

.list-section {
  margin-top: 28px;
}

.list-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.refresh-button {
  font-size: 0.86rem;
}

.invites-loading,
.invites-empty {
  margin: 18px 0 0;
}

.invite-list {
  display: grid;
  gap: 12px;
  margin: 16px 0 0;
  padding: 0;
  list-style: none;
}

.invite-item {
  padding: 16px 18px;
  border: 1px solid var(--jw-line);
  border-radius: var(--jw-radius-md);
  background: var(--jw-paper);
}

.invite-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.invite-prefix {
  color: var(--jw-ink-strong);
  font-size: 1rem;
  font-weight: 700;
}

.invite-status {
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--jw-paper-muted);
  color: var(--jw-muted);
  font-size: 0.78rem;
  font-weight: 700;
}

.invite-status[data-status='active'] {
  background: var(--jw-brand-soft);
  color: var(--jw-brand);
}

.invite-status[data-status='redeemed'] {
  background: var(--jw-accent-soft);
  color: var(--jw-warn);
}

.invite-status[data-status='revoked'],
.invite-status[data-status='expired'] {
  background: var(--jw-paper-muted);
  color: var(--jw-muted);
}

.invite-meta {
  margin: 8px 0 0;
  color: var(--jw-muted);
  font-size: 0.85rem;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.invite-item .jw-actions-row {
  margin-top: 10px;
}
</style>
