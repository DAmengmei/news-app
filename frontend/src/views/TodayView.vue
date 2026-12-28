<script setup lang="ts">
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
</script>

<template>
  <section class="today" aria-labelledby="today-title">
    <p class="jw-brand-eyebrow">今日经纬 · 今日</p>
    <h1 id="today-title" class="today-title">今日简报</h1>
    <p class="today-lead">
      你好，{{ auth.user?.email }}。页面框架与登录安全已就绪。
    </p>

    <div class="jw-card today-card">
      <h2 class="today-subtitle">当前阶段</h2>
      <ul class="today-list">
        <li>成员会话、管理员二次验证绑定、邀请与受邀注册、找回密码已就绪。</li>
        <li>今日简报正文、搜索、关注、收藏与账号管理将在后续任务逐步开放。</li>
        <li>未开放的入口已禁用，不会展示占位新闻或虚构内容。</li>
      </ul>
      <div v-if="auth.isAdmin && auth.totpEnabled" class="today-admin">
        <h3 class="today-admin-title">管理员</h3>
        <p class="jw-hint">
          生成和撤销 48 小时邀请码；邀请码明文仅显示一次。成员与来源管理将在后续任务开放。
        </p>
        <RouterLink class="jw-btn jw-btn-primary" to="/admin/invites">
          邀请管理
        </RouterLink>
      </div>
      <p class="jw-hint today-env">
        当前环境：本地开发 / 合成数据演练；摘要为 stub、邮件为 capture、推送为 stub。
      </p>
    </div>
  </section>
</template>

<style scoped>
.today-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(2rem, 6vw, 2.8rem);
  letter-spacing: 0.04em;
}

.today-lead {
  margin: 14px 0 0;
  color: var(--jw-muted);
  font-size: clamp(1rem, 2.4vw, 1.08rem);
  line-height: 1.85;
}

.today-card {
  margin-top: 26px;
  padding: clamp(20px, 4vw, 32px);
}

.today-subtitle {
  margin: 0 0 12px;
  font-size: 1.16rem;
}

.today-list {
  margin: 0;
  padding-left: 1.25em;
  display: grid;
  gap: 10px;
  line-height: 1.8;
}

.today-env {
  margin-bottom: 0;
  padding-top: 14px;
  border-top: 1px dashed var(--jw-line);
}

.today-admin {
  margin: 20px 0;
  padding: 16px 0;
  border-top: 1px dashed var(--jw-line);
  border-bottom: 1px dashed var(--jw-line);
}

.today-admin-title {
  margin-bottom: 4px;
  font-size: 1rem;
}

.today-admin .jw-hint {
  margin: 0 0 12px;
}
</style>
