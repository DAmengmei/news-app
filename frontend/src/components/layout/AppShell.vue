<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'

import { useAuthStore } from '../../stores/auth'

interface NavItem {
  key: string
  label: string
  glyph: string
  to?: string
  enabled: boolean
}

const auth = useAuthStore()
const router = useRouter()
const loggingOut = ref(false)

const navItems: NavItem[] = [
  { key: 'today', label: '今日', glyph: '今', to: '/today', enabled: true },
  { key: 'search', label: '搜索', glyph: '搜', enabled: false },
  { key: 'follow', label: '关注', glyph: '关', enabled: false },
  { key: 'bookmarks', label: '收藏', glyph: '藏', enabled: false },
  { key: 'me', label: '我的', glyph: '我', enabled: false },
]

async function signOut(): Promise<void> {
  if (loggingOut.value) {
    return
  }
  loggingOut.value = true
  try {
    await auth.logout()
  } catch {
    // 会话可能已失效；前端清理登录态后同样回到登录页。
  } finally {
    loggingOut.value = false
    await router.replace('/login')
  }
}
</script>

<template>
  <div class="shell">
    <aside class="sidebar" aria-label="侧栏">
      <RouterLink class="brand" to="/today">
        <span class="brand-mark" aria-hidden="true">经</span>
        <span class="brand-name">今日经纬</span>
      </RouterLink>

      <nav class="side-nav" aria-label="桌面主导航">
        <template v-for="item in navItems" :key="item.key">
          <RouterLink
            v-if="item.enabled && item.to"
            class="nav-item"
            :to="item.to"
          >
            <span class="nav-glyph" aria-hidden="true">{{ item.glyph }}</span>
            <span>{{ item.label }}</span>
          </RouterLink>
          <button
            v-else
            class="nav-item"
            type="button"
            disabled
            aria-disabled="true"
            :title="`${item.label}将在后续任务开放`"
          >
            <span class="nav-glyph" aria-hidden="true">{{ item.glyph }}</span>
            <span>{{ item.label }}</span>
            <span class="nav-soon">待开放</span>
          </button>
        </template>
        <RouterLink
          v-if="auth.isAdmin && auth.totpEnabled"
          class="nav-item admin-entry"
          to="/admin/invites"
        >
          <span class="nav-glyph" aria-hidden="true">邀</span>
          <span>邀请管理</span>
        </RouterLink>
      </nav>

      <div class="sidebar-footer">
        <p class="user-email">{{ auth.user?.email }}</p>
        <p class="user-role">
          {{ auth.isAdmin ? '管理员' : '成员' }}
          <template v-if="auth.isAdmin"> · 二次验证已启用</template>
        </p>
        <button
          class="jw-btn jw-btn-ghost jw-btn-block signout"
          type="button"
          :disabled="loggingOut"
          @click="signOut"
        >
          {{ loggingOut ? '正在退出…' : '退出登录' }}
        </button>
      </div>
    </aside>

    <div class="content">
      <header class="mobile-header">
        <RouterLink class="brand brand-mobile" to="/today">
          <span class="brand-mark" aria-hidden="true">经</span>
          <span class="brand-name">今日经纬</span>
        </RouterLink>
        <div class="mobile-account">
          <span class="mobile-email">{{ auth.user?.email }}</span>
          <button
            class="mobile-signout"
            type="button"
            :disabled="loggingOut"
            @click="signOut"
          >
            {{ loggingOut ? '退出中…' : '退出登录' }}
          </button>
        </div>
      </header>

      <main class="main">
        <RouterView />
      </main>
    </div>

    <nav class="tabbar" aria-label="移动端主导航">
      <template v-for="item in navItems" :key="item.key">
        <RouterLink
          v-if="item.enabled && item.to"
          class="tab-item"
          :to="item.to"
        >
          <span class="tab-glyph" aria-hidden="true">{{ item.glyph }}</span>
          <span>{{ item.label }}</span>
        </RouterLink>
        <button
          v-else
          class="tab-item"
          type="button"
          disabled
          aria-disabled="true"
          :title="`${item.label}将在后续任务开放`"
        >
          <span class="tab-glyph" aria-hidden="true">{{ item.glyph }}</span>
          <span>{{ item.label }}</span>
        </button>
      </template>
    </nav>
  </div>
</template>

<style scoped>
.shell {
  display: grid;
  grid-template-columns: var(--jw-sidebar-width) minmax(0, 1fr);
  min-height: 100vh;
  background: var(--jw-canvas);
}

.sidebar {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 18px;
  height: 100vh;
  padding: 24px 14px 18px;
  background: var(--jw-sidebar-bg);
  color: var(--jw-sidebar-ink);
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--jw-sidebar-ink);
  text-decoration: none;
}

.brand:hover {
  text-decoration: none;
}

.brand-mark {
  display: inline-grid;
  place-items: center;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  border-radius: 10px;
  background: var(--jw-accent);
  color: #fff;
  font-family: var(--jw-font-serif);
  font-size: 1.05rem;
  font-weight: 700;
}

.brand-name {
  font-family: var(--jw-font-serif);
  font-size: 1.3rem;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.side-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 8px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 11px;
  width: 100%;
  min-height: 46px;
  padding: 0 11px;
  border: 0;
  border-radius: var(--jw-radius-sm);
  background: transparent;
  color: var(--jw-sidebar-ink);
  font: inherit;
  font-size: 0.96rem;
  text-align: left;
  text-decoration: none;
}

.nav-item:hover:not(:disabled) {
  background: var(--jw-sidebar-hover);
  text-decoration: none;
}

.nav-item.router-link-active {
  background: var(--jw-sidebar-active);
  color: #fff;
  font-weight: 700;
}

.nav-glyph {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.1);
  font-size: 0.8rem;
  font-weight: 700;
}

.nav-item:disabled {
  color: var(--jw-sidebar-muted);
  opacity: 0.72;
}

.nav-soon {
  margin-left: auto;
  font-size: 0.68rem;
  letter-spacing: 0.04em;
  opacity: 0.8;
}

.sidebar-footer {
  margin-top: auto;
  padding-top: 14px;
  border-top: 1px solid rgba(255, 255, 255, 0.14);
}

.user-email {
  margin: 0 0 2px;
  overflow-wrap: anywhere;
  color: var(--jw-sidebar-ink);
  font-size: 0.84rem;
  font-weight: 700;
  line-height: 1.5;
}

.user-role {
  margin: 0 0 10px;
  color: var(--jw-sidebar-muted);
  font-size: 0.76rem;
}

.signout {
  color: var(--jw-sidebar-ink);
  border-color: rgba(255, 255, 255, 0.24);
  font-size: 0.85rem;
}

.signout:hover:not(:disabled) {
  border-color: var(--jw-accent);
  background: rgba(255, 255, 255, 0.08);
}

.content {
  min-width: 0;
}

.mobile-header {
  display: none;
}

.main {
  width: 100%;
  max-width: var(--jw-max-content);
  margin: 0 auto;
  padding: 36px clamp(20px, 4vw, 48px) 56px;
}

.tabbar {
  display: none;
}

@media (max-width: 740px) {
  .shell {
    display: block;
    min-height: 100vh;
  }

  .sidebar {
    display: none;
  }

  .mobile-header {
    position: sticky;
    top: 0;
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    min-height: 56px;
    padding: 8px 16px;
    background: var(--jw-sidebar-bg);
    color: var(--jw-sidebar-ink);
  }

  .brand-mobile .brand-name {
    font-size: 1.1rem;
  }

  .mobile-account {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }

  .mobile-email {
    overflow: hidden;
    max-width: 42vw;
    color: var(--jw-sidebar-muted);
    font-size: 0.78rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .mobile-signout {
    min-height: var(--jw-touch);
    padding: 0 12px;
    border: 1px solid rgba(255, 255, 255, 0.28);
    border-radius: 999px;
    background: transparent;
    color: var(--jw-sidebar-ink);
    font: inherit;
    font-size: 0.8rem;
  }

  .main {
    padding: 24px 18px calc(var(--jw-tabbar-height) + 34px + env(safe-area-inset-bottom));
  }

  .tabbar {
    position: fixed;
    right: 0;
    bottom: 0;
    left: 0;
    z-index: 30;
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    min-height: var(--jw-tabbar-height);
    padding-bottom: env(safe-area-inset-bottom);
    border-top: 1px solid var(--jw-line);
    background: var(--jw-paper);
  }

  .tab-item {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    min-height: 56px;
    padding: 4px 2px;
    border: 0;
    background: transparent;
    color: var(--jw-muted);
    font: inherit;
    font-size: 0.76rem;
    text-decoration: none;
  }

  .tab-item.router-link-active {
    color: var(--jw-brand);
    font-weight: 700;
  }

  .tab-item:disabled {
    opacity: 0.55;
  }

  .tab-glyph {
    display: inline-grid;
    place-items: center;
    width: 28px;
    height: 28px;
    border-radius: 9px;
    background: var(--jw-brand-soft);
    font-size: 0.76rem;
    font-weight: 700;
  }
}
</style>
