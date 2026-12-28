<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

type ReadinessState = 'checking' | 'ready' | 'unavailable'

interface ReadinessResponse {
  ok?: boolean
  data?: {
    status?: string
  }
}

const readiness = ref<ReadinessState>('checking')

const statusText = computed(() => {
  if (readiness.value === 'ready') {
    return '服务已就绪 · 可以登录'
  }
  if (readiness.value === 'unavailable') {
    return '服务暂不可用，请稍后重试'
  }
  return '正在确认服务状态…'
})

async function checkReadiness(): Promise<void> {
  readiness.value = 'checking'
  try {
    const response = await fetch('/api/v1/health/ready', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    })
    const payload = (await response.json()) as ReadinessResponse
    readiness.value =
      response.ok && payload.ok === true && payload.data?.status === 'ready'
        ? 'ready'
        : 'unavailable'
  } catch {
    readiness.value = 'unavailable'
  }
}

onMounted(() => {
  void checkReadiness()
})
</script>

<template>
  <main class="jw-page">
    <section class="jw-card jw-auth-card" aria-labelledby="welcome-title">
      <p class="jw-brand-eyebrow">全球热点 · 中文简报</p>
      <h1 id="welcome-title" class="jw-brand-title">今日经纬</h1>
      <p class="welcome-lead">
        把亚洲、北美与欧洲过去 24 小时的新进展，整理成属于你的早报、午报与晚报。
      </p>

      <ul class="welcome-facts" aria-label="应用特性">
        <li><strong>14</strong><span>个新闻分类</span></li>
        <li><strong>3</strong><span>个地域频道</span></li>
        <li><strong>3</strong><span>份每日简报</span></li>
      </ul>

      <div class="status-row">
        <p
          class="welcome-status"
          role="status"
          aria-live="polite"
          :data-status="readiness"
        >
          <span class="welcome-dot" aria-hidden="true"></span>{{ statusText }}
        </p>
        <button
          v-if="readiness === 'unavailable'"
          type="button"
          class="jw-btn jw-btn-primary"
          @click="checkReadiness"
        >
          重新连接
        </button>
      </div>

      <div class="jw-actions-row">
        <RouterLink class="jw-btn jw-btn-primary" to="/login">成员登录</RouterLink>
        <RouterLink class="jw-btn jw-btn-ghost" to="/register">
          输入邀请码注册
        </RouterLink>
      </div>

      <hr class="jw-divider" />

      <p class="jw-hint welcome-note">
        小圈层私密简报：阅读记录与偏好只属于你。受邀注册、登录、管理员邀请与找回密码现已开放；简报正文、搜索、关注与推送将在后续任务开放。
      </p>
      <p class="jw-hint">
        <RouterLink class="jw-inline-link" to="/forgot-password">
          忘记密码？
        </RouterLink>
      </p>
    </section>
  </main>
</template>

<style scoped>
.welcome-lead {
  max-width: 34em;
  margin: 20px 0 0;
  font-size: clamp(1rem, 2.4vw, 1.08rem);
  line-height: 1.9;
}

.welcome-facts {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 26px 0 0;
  padding: 0;
  list-style: none;
}

.welcome-facts li {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 14px 16px;
  border-top: 3px solid var(--jw-accent);
  border-radius: var(--jw-radius-sm);
  background: var(--jw-paper-muted);
  color: var(--jw-muted);
  font-size: 0.86rem;
}

.welcome-facts strong {
  color: var(--jw-brand-deep);
  font-family: var(--jw-font-serif);
  font-size: 1.6rem;
  line-height: 1.2;
}

.status-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 28px;
  padding-top: 20px;
  border-top: 1px dashed var(--jw-line);
}

.welcome-status {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
}

.welcome-dot {
  width: 10px;
  height: 10px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--jw-warn);
}

.welcome-status[data-status='ready'] .welcome-dot {
  background: var(--jw-ok);
}

.welcome-status[data-status='unavailable'] {
  color: var(--jw-warn);
}

.welcome-status[data-status='unavailable'] .welcome-dot {
  background: var(--jw-warn);
}

.welcome-note {
  margin-bottom: 0;
}

@media (max-width: 520px) {
  .welcome-facts {
    grid-template-columns: 1fr;
  }

  .welcome-facts li {
    flex-direction: row;
    align-items: baseline;
    gap: 10px;
  }
}
</style>
