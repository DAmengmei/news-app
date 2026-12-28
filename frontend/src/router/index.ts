import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '../stores/auth'
import AppShell from '../components/layout/AppShell.vue'
import Welcome from '../views/AuthViews/Welcome.vue'
import Login from '../views/AuthViews/Login.vue'
import ForgotPassword from '../views/AuthViews/ForgotPassword.vue'
import RegisterStepper from '../views/AuthViews/RegisterStepper.vue'
import ResetPassword from '../views/AuthViews/ResetPassword.vue'
import TotpSetup from '../views/AuthViews/TotpSetup.vue'
import Invites from '../views/AdminViews/Invites.vue'
import TodayView from '../views/TodayView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/welcome' },
    { path: '/welcome', name: 'welcome', component: Welcome },
    { path: '/login', name: 'login', component: Login },
    { path: '/register', name: 'register', component: RegisterStepper },
    {
      path: '/forgot-password',
      name: 'forgot-password',
      component: ForgotPassword,
    },
    {
      path: '/reset-password',
      name: 'reset-password',
      component: ResetPassword,
    },
    {
      path: '/totp-setup',
      name: 'totp-setup',
      component: TotpSetup,
      meta: { requiresAuth: true },
    },
    {
      path: '/today',
      component: AppShell,
      meta: { requiresAuth: true },
      children: [{ path: '', name: 'today', component: TodayView }],
    },
    {
      path: '/admin',
      component: AppShell,
      meta: { requiresAuth: true, requiresAdmin: true },
      children: [
        { path: '', redirect: { name: 'admin-invites' } },
        { path: 'invites', name: 'admin-invites', component: Invites },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/welcome' },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.initialized) {
    await auth.bootstrap()
  }
  if (to.meta.requiresAuth === true) {
    if (!auth.isAuthenticated) {
      return { name: 'login', query: { next: to.fullPath } }
    }
    if (auth.adminNeedsSetup && to.name !== 'totp-setup') {
      return { name: 'totp-setup' }
    }
  }
  if (to.meta.requiresAdmin === true && auth.isAuthenticated) {
    if (!auth.isAdmin) {
      return { name: 'today' }
    }
    if (!auth.totpEnabled) {
      return { name: 'totp-setup' }
    }
  }
  if (to.name === 'totp-setup') {
    if (!auth.isAuthenticated) {
      return { name: 'login' }
    }
    if (!auth.isAdmin) {
      return { name: 'today' }
    }
    if (auth.totpEnabled) {
      return { name: 'today' }
    }
  }
  if (to.name === 'login' && auth.isAuthenticated) {
    if (auth.adminNeedsSetup) {
      return { name: 'totp-setup' }
    }
    if (auth.isAdmin) {
      return { name: 'today' }
    }
    if (auth.user?.onboarding_completed === false) {
      return { name: 'register' }
    }
    return { name: 'today' }
  }
  if (to.name === 'register' && auth.isAuthenticated) {
    if (auth.isAdmin) {
      return auth.adminNeedsSetup ? { name: 'totp-setup' } : { name: 'today' }
    }
    if (auth.user?.onboarding_completed !== false) {
      return { name: 'today' }
    }
  }
  return true
})

export default router
