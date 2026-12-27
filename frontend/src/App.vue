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
    return '服务已就绪 · 可以进入简报'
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
  <main class="startup">
    <section class="paper" aria-labelledby="app-title">
      <p class="eyebrow">全球热点 · 中文简报</p>
      <h1 id="app-title">今日经纬</h1>
      <p class="lead">
        把亚洲、北美与欧洲过去 24 小时的新进展，整理成属于你的早报、午报与晚报。
      </p>

      <ul class="facts" aria-label="应用特性">
        <li><strong>14</strong><span>个新闻分类</span></li>
        <li><strong>3</strong><span>个地域频道</span></li>
        <li><strong>3</strong><span>份每日简报</span></li>
      </ul>

      <div class="status-row">
        <p
          class="status"
          role="status"
          aria-live="polite"
          :data-status="readiness"
        >
          <span class="dot" aria-hidden="true"></span>{{ statusText }}
        </p>
        <button
          v-if="readiness === 'unavailable'"
          type="button"
          class="retry"
          @click="checkReadiness"
        >
          重新连接
        </button>
      </div>

      <p class="footnote">
        当前为工程启动页 · 新闻将在应用内直接阅读原文
      </p>
    </section>
  </main>
</template>

<style>
html,
body,
#app {
  min-height: 100%;
  margin: 0;
}

body {
  background: #f5f6f1;
}

@media (prefers-color-scheme: dark) {
  body {
    background: #0a1211;
  }
}
</style>

<style scoped>
.startup {
  --paper: #fffefa;
  --canvas: #f5f6f1;
  --ink: #273b3a;
  --ink-strong: #162f30;
  --brand: #006959;
  --brand-deep: #0d403d;
  --accent: #d67b3a;
  --muted: #5d6f6c;
  --line: rgba(13, 64, 61, 0.14);
  --ok: #1d7a5f;
  --warn: #b35e25;

  box-sizing: border-box;
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 32px 20px;
  color: var(--ink);
  background:
    radial-gradient(circle at 12% 10%, rgba(0, 105, 89, 0.1), transparent 42%),
    radial-gradient(circle at 88% 88%, rgba(214, 123, 58, 0.12), transparent 46%),
    var(--canvas);
  font-family:
    'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif;
}

.paper {
  box-sizing: border-box;
  width: min(100%, 680px);
  padding: clamp(28px, 6vw, 56px);
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: 20px;
  box-shadow: 0 24px 60px rgba(13, 64, 61, 0.12);
}

.eyebrow {
  margin: 0 0 14px;
  color: var(--brand);
  font-size: 0.86rem;
  font-weight: 700;
  letter-spacing: 0.22em;
}

h1 {
  margin: 0;
  color: var(--ink-strong);
  font-family: 'Noto Serif SC', 'Songti SC', Georgia, 'Times New Roman', serif;
  font-size: clamp(2.8rem, 9vw, 4.6rem);
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: 1.15;
}

.lead {
  max-width: 34em;
  margin: 22px 0 0;
  font-size: clamp(1.02rem, 2.4vw, 1.16rem);
  line-height: 1.9;
}

.facts {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 30px 0 0;
  padding: 0;
  list-style: none;
}

.facts li {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 16px;
  border-top: 3px solid var(--accent);
  border-radius: 10px;
  background: rgba(13, 64, 61, 0.05);
  font-size: 0.86rem;
  color: var(--muted);
}

.facts strong {
  color: var(--brand-deep);
  font-family: 'Noto Serif SC', Georgia, serif;
  font-size: 1.65rem;
  line-height: 1.2;
}

.status-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 30px;
  padding-top: 22px;
  border-top: 1px dashed var(--line);
}

.status {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
}

.dot {
  width: 10px;
  height: 10px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--warn);
}

.status[data-status='ready'] .dot {
  background: var(--ok);
}

.status[data-status='unavailable'] {
  color: var(--warn);
}

.status[data-status='unavailable'] .dot {
  background: var(--warn);
}

.retry {
  min-width: 44px;
  min-height: 44px;
  padding: 0 20px;
  border: 1px solid var(--brand);
  border-radius: 999px;
  background: var(--brand);
  color: #fff;
  font: inherit;
  font-weight: 700;
  cursor: pointer;
}

.retry:hover {
  background: var(--brand-deep);
}

.retry:focus-visible {
  outline: 3px solid var(--accent);
  outline-offset: 3px;
}

.footnote {
  margin: 22px 0 0;
  color: var(--muted);
  font-size: 0.8rem;
  line-height: 1.7;
}

@media (max-width: 520px) {
  .facts {
    grid-template-columns: 1fr;
  }

  .facts li {
    flex-direction: row;
    align-items: baseline;
    gap: 10px;
  }
}

@media (prefers-color-scheme: dark) {
  .startup {
    --paper: #0f1a19;
    --canvas: #0a1211;
    --ink: #dce7e4;
    --ink-strong: #f4f9f7;
    --brand: #2ea895;
    --brand-deep: #8fd4c5;
    --accent: #e8965a;
    --muted: #9fb3af;
    --line: rgba(220, 231, 228, 0.16);
    --ok: #62c7a6;
    --warn: #e8965a;
  }

  .paper {
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.36);
  }

  .facts li {
    background: rgba(220, 231, 228, 0.05);
  }
}
</style>
