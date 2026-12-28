<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { registerStart, registerVerify } from '../../api/auth'
import { ApiError } from '../../api/client'
import CategoryPicker from '../../components/common/CategoryPicker.vue'
import PasswordField from '../../components/common/PasswordField.vue'
import { safeNextPath } from '../../router/next'
import { useAuthStore } from '../../stores/auth'
import { usePreferencesStore } from '../../stores/preferences'

type RegisterStep = 1 | 2 | 3 | 4 | 5

interface ResumeState {
  inviteCode: string
  email: string
  registerTicket: string
  expiresAt: number
}

const RESUME_KEY = 'jw.register.resume.v1'
const TIMEZONE_OPTIONS = [
  'Asia/Shanghai',
  'Asia/Hong_Kong',
  'Asia/Tokyo',
  'Asia/Singapore',
  'Europe/London',
  'Europe/Paris',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'UTC',
]
const REGISTER_STEPS = [
  { number: 1, label: '邀请与邮箱' },
  { number: 2, label: '验证邮箱' },
  { number: 3, label: '设置密码' },
  { number: 4, label: '关注偏好' },
  { number: 5, label: '提醒时段' },
] as const

const auth = useAuthStore()
const preferencesStore = usePreferencesStore()
const route = useRoute()
const router = useRouter()

const step = ref<RegisterStep>(1)
const busy = ref(false)
const errorMessage = ref('')
const noticeMessage = ref('')

const inviteCode = ref('')
const email = ref('')
const acceptedTerms = ref(false)
const otpCode = ref('')
const registerTicket = ref('')
const ticketExpiresAt = ref(0)
const password = ref('')
const passwordConfirm = ref('')
const deviceName = ref('')

const cooldownRemaining = ref(0)
let cooldownTimer: ReturnType<typeof setInterval> | null = null

const onboardingLoading = ref(false)
const onboardingLoadError = ref('')
const selectedRegions = ref<string[]>([])
const selectedCategories = ref<string[]>([])

const timezone = ref('Asia/Shanghai')
const slotMorningEnabled = ref(true)
const slotNoonEnabled = ref(true)
const slotEveningEnabled = ref(true)
const slotMorning = ref('07:30')
const slotNoon = ref('12:30')
const slotEvening = ref('19:30')

const onboardingMode = computed(
  () =>
    auth.isAuthenticated &&
    auth.user?.role === 'member' &&
    auth.user.onboarding_completed === false,
)
const taxonomy = computed(() => preferencesStore.taxonomy)
const nextTarget = computed(() => safeNextPath(route.query.next))
const pageTitle = computed(() =>
  step.value >= 4 ? '完善简报设置' : '受邀注册',
)
const eyebrow = computed(() =>
  step.value >= 4 ? '今日经纬 · 偏好引导' : '今日经纬 · 受邀加入',
)

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 && error.retryAfterSec && error.retryAfterSec > 0) {
      return `${error.message}（请在约 ${error.retryAfterSec} 秒后重试）`
    }
    return error.message
  }
  return '请求失败，请稍后重试'
}

function stepClass(stepNumber: number): string {
  if (stepNumber < step.value) {
    return 'done'
  }
  return stepNumber === step.value ? 'current' : 'todo'
}

function clearCooldown(): void {
  if (cooldownTimer !== null) {
    clearInterval(cooldownTimer)
    cooldownTimer = null
  }
}

function startCooldown(seconds: number): void {
  clearCooldown()
  cooldownRemaining.value = Math.max(0, Math.ceil(seconds))
  if (cooldownRemaining.value <= 0) {
    return
  }
  cooldownTimer = setInterval(() => {
    cooldownRemaining.value = Math.max(0, cooldownRemaining.value - 1)
    if (cooldownRemaining.value <= 0) {
      clearCooldown()
    }
  }, 1000)
}

function clearResume(): void {
  registerTicket.value = ''
  ticketExpiresAt.value = 0
  try {
    sessionStorage.removeItem(RESUME_KEY)
  } catch {
    // 浏览器存储不可用时仅放弃本次续办提示，不影响注册流程。
  }
}

function saveResume(): void {
  const state: ResumeState = {
    inviteCode: inviteCode.value,
    email: email.value,
    registerTicket: registerTicket.value,
    expiresAt: ticketExpiresAt.value,
  }
  try {
    sessionStorage.setItem(RESUME_KEY, JSON.stringify(state))
  } catch {
    // 无法持久化续办信息时仍可在本页完成后续步骤。
  }
}

function loadResume(): ResumeState | null {
  try {
    const raw = sessionStorage.getItem(RESUME_KEY)
    if (!raw) {
      return null
    }
    const parsed = JSON.parse(raw) as Partial<ResumeState>
    if (
      typeof parsed.inviteCode !== 'string' ||
      typeof parsed.email !== 'string' ||
      typeof parsed.registerTicket !== 'string' ||
      typeof parsed.expiresAt !== 'number' ||
      parsed.expiresAt <= Date.now()
    ) {
      sessionStorage.removeItem(RESUME_KEY)
      return null
    }
    return parsed as ResumeState
  } catch {
    return null
  }
}

function deviceType(): 'desktop_web' | 'mobile_web' {
  return window.innerWidth <= 740 ? 'mobile_web' : 'desktop_web'
}

function applyPreferencesToForm(): void {
  const preferences = preferencesStore.preferences
  if (!preferences) {
    return
  }
  timezone.value = preferences.timezone
  slotMorningEnabled.value = preferences.slot_morning_enabled
  slotNoonEnabled.value = preferences.slot_noon_enabled
  slotEveningEnabled.value = preferences.slot_evening_enabled
  slotMorning.value = preferences.slot_morning
  slotNoon.value = preferences.slot_noon
  slotEvening.value = preferences.slot_evening
}

async function enterOnboarding(): Promise<void> {
  step.value = 4
  errorMessage.value = ''
  noticeMessage.value = ''
  onboardingLoading.value = true
  onboardingLoadError.value = ''
  try {
    await preferencesStore.load(true)
    const loadedTaxonomy = preferencesStore.taxonomy
    const preferences = preferencesStore.preferences
    if (!loadedTaxonomy || !preferences) {
      throw new Error('preferences_missing')
    }
    applyPreferencesToForm()
    const regionKeys = new Set(loadedTaxonomy.regions.map((region) => region.key))
    const categoryKeys = new Set(
      loadedTaxonomy.categories.map((category) => String(category.id)),
    )
    const regionFollows = preferences.follows
      .filter(
        (item) =>
          item.target_type === 'region' && regionKeys.has(item.target_key),
      )
      .map((item) => item.target_key)
    const categoryFollows = preferences.follows
      .filter(
        (item) =>
          item.target_type === 'category' && categoryKeys.has(item.target_key),
      )
      .map((item) => item.target_key)
    if (regionFollows.length > 0 || categoryFollows.length > 0) {
      selectedRegions.value = Array.from(new Set(regionFollows))
      selectedCategories.value = Array.from(new Set(categoryFollows))
    } else {
      selectedRegions.value = loadedTaxonomy.regions.map((region) => region.key)
      selectedCategories.value = loadedTaxonomy.categories
        .filter((category) => category.is_legacy)
        .map((category) => String(category.id))
    }
  } catch (error) {
    onboardingLoadError.value = `分类与偏好加载失败：${errorText(error)}`
  } finally {
    onboardingLoading.value = false
  }
}

async function handleSendOtp(): Promise<void> {
  errorMessage.value = ''
  noticeMessage.value = ''
  if (busy.value) {
    return
  }
  if (!inviteCode.value.trim() || !email.value.trim() || !acceptedTerms.value) {
    errorMessage.value = '请填写邀请码和邮箱，并勾选同意服务条款与隐私说明'
    return
  }
  busy.value = true
  try {
    const result = await registerStart({
      invite_code: inviteCode.value.trim(),
      email: email.value.trim(),
      accepted_terms: acceptedTerms.value,
    })
    noticeMessage.value = result.message
    otpCode.value = ''
    step.value = 2
    startCooldown(result.resend_cooldown_sec)
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

async function handleResendOtp(): Promise<void> {
  errorMessage.value = ''
  if (busy.value || cooldownRemaining.value > 0) {
    return
  }
  busy.value = true
  try {
    const result = await registerStart({
      invite_code: inviteCode.value.trim(),
      email: email.value.trim(),
      accepted_terms: acceptedTerms.value,
    })
    noticeMessage.value = result.message
    otpCode.value = ''
    startCooldown(result.resend_cooldown_sec)
  } catch (error) {
    if (error instanceof ApiError && error.status === 429 && error.retryAfterSec) {
      startCooldown(error.retryAfterSec)
    }
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

async function handleVerifyOtp(): Promise<void> {
  errorMessage.value = ''
  if (busy.value) {
    return
  }
  if (!/^\d{6}$/.test(otpCode.value.trim())) {
    errorMessage.value = '请输入 6 位数字验证码'
    return
  }
  busy.value = true
  try {
    const result = await registerVerify(email.value.trim(), otpCode.value.trim())
    registerTicket.value = result.register_ticket
    ticketExpiresAt.value = Date.now() + result.expires_in_sec * 1000
    saveResume()
    noticeMessage.value = '邮箱验证成功，请在 15 分钟内设置密码完成注册。'
    errorMessage.value = ''
    step.value = 3
    clearCooldown()
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

function handleChangeEmail(): void {
  step.value = 1
  otpCode.value = ''
  errorMessage.value = ''
  noticeMessage.value = ''
  clearCooldown()
}

function handleRestartRegistration(): void {
  clearResume()
  password.value = ''
  passwordConfirm.value = ''
  otpCode.value = ''
  step.value = 1
  errorMessage.value = ''
  noticeMessage.value = ''
  clearCooldown()
}

async function handleCompletePassword(): Promise<void> {
  errorMessage.value = ''
  if (busy.value) {
    return
  }
  if (password.value !== passwordConfirm.value) {
    errorMessage.value = '两次输入的密码不一致'
    return
  }
  busy.value = true
  try {
    const result = await auth.completeRegistration({
      invite_code: inviteCode.value.trim(),
      register_ticket: registerTicket.value,
      password: password.value,
      password_confirm: passwordConfirm.value,
      device_name: deviceName.value.trim() || undefined,
      device_type: deviceType(),
    })
    if (result.status !== 'authenticated') {
      errorMessage.value = '注册状态未完成，请重试'
      return
    }
    password.value = ''
    passwordConfirm.value = ''
    registerTicket.value = ''
    ticketExpiresAt.value = 0
    clearResume()
    await enterOnboarding()
  } catch (error) {
    errorMessage.value = errorText(error)
  } finally {
    busy.value = false
  }
}

async function handleSaveFollows(): Promise<void> {
  errorMessage.value = ''
  if (preferencesStore.saving) {
    return
  }
  if (!preferencesStore.taxonomy) {
    errorMessage.value = '分类尚未加载，请重试或跳过此步'
    return
  }
  const preserved = (preferencesStore.preferences?.follows ?? []).filter(
    (item) => item.target_type === 'person' || item.target_type === 'topic',
  )
  const follows = [
    ...selectedRegions.value.map((key) => ({
      target_type: 'region' as const,
      target_key: key,
    })),
    ...selectedCategories.value.map((key) => ({
      target_type: 'category' as const,
      target_key: key,
    })),
    ...preserved,
  ]
  try {
    await preferencesStore.save({ follows })
    applyPreferencesToForm()
    noticeMessage.value = '关注偏好已保存'
    errorMessage.value = ''
    step.value = 5
    onboardingLoadError.value = ''
  } catch (error) {
    errorMessage.value = errorText(error)
  }
}

function handleSkipFollows(): void {
  errorMessage.value = ''
  noticeMessage.value = ''
  applyPreferencesToForm()
  step.value = 5
}

async function handleFinishOnboarding(): Promise<void> {
  errorMessage.value = ''
  if (preferencesStore.saving || busy.value) {
    return
  }
  const payload = {
    timezone: timezone.value.trim(),
    slot_morning_enabled: slotMorningEnabled.value,
    slot_noon_enabled: slotNoonEnabled.value,
    slot_evening_enabled: slotEveningEnabled.value,
    slot_morning: slotMorning.value,
    slot_noon: slotNoon.value,
    slot_evening: slotEvening.value,
  }
  try {
    await preferencesStore.save(payload)
  } catch (error) {
    errorMessage.value = errorText(error)
    return
  }
  try {
    const result = await preferencesStore.completeOnboarding()
    auth.applyUser(result.user)
    await router.replace(nextTarget.value)
  } catch (error) {
    errorMessage.value = `已保存提醒时段，但尚未完成引导：${errorText(error)}`
  }
}

async function handleSkipOnboarding(): Promise<void> {
  await router.replace(nextTarget.value)
}

onMounted(async () => {
  if (onboardingMode.value) {
    await enterOnboarding()
    return
  }
  if (auth.isAuthenticated) {
    await router.replace(auth.adminNeedsSetup ? '/totp-setup' : '/today')
    return
  }
  const resume = loadResume()
  if (resume) {
    inviteCode.value = resume.inviteCode
    email.value = resume.email
    registerTicket.value = resume.registerTicket
    ticketExpiresAt.value = resume.expiresAt
    step.value = 3
    noticeMessage.value = '已恢复上次的邮箱验证，请在有效期内设置密码。'
  }
})

onBeforeUnmount(() => {
  clearCooldown()
})
</script>

<template>
  <main class="jw-page">
    <section class="jw-card register-card" aria-labelledby="register-title">
      <p class="jw-brand-eyebrow">{{ eyebrow }}</p>
      <h1 id="register-title" class="register-title">{{ pageTitle }}</h1>

      <ol class="register-steps" aria-label="注册步骤">
        <li
          v-for="item in REGISTER_STEPS"
          :key="item.number"
          :class="stepClass(item.number)"
          :aria-current="step === item.number ? 'step' : undefined"
        >
          <span class="step-number" aria-hidden="true">{{ item.number }}</span>
          <span>{{ item.label }}</span>
        </li>
      </ol>

      <p
        v-if="noticeMessage"
        class="register-notice"
        role="status"
        aria-live="polite"
      >
        {{ noticeMessage }}
      </p>
      <p
        v-if="errorMessage"
        class="jw-error"
        role="alert"
        aria-live="assertive"
      >
        {{ errorMessage }}
      </p>

      <template v-if="step === 1">
        <p class="jw-muted register-lead">
          今日经纬采用亲友邀请制。请填写管理员提供的 48 小时有效邀请码与你的邮箱，我们会发送 6 位一次性验证码。
        </p>
        <form novalidate @submit.prevent="handleSendOtp">
          <div class="jw-field">
            <label for="register-invite-code">邀请码</label>
            <input
              id="register-invite-code"
              v-model="inviteCode"
              class="jw-input jw-mono"
              type="text"
              name="invite_code"
              autocomplete="off"
              autocapitalize="characters"
              spellcheck="false"
              maxlength="64"
              placeholder="例如：ABCD-EFGH-JKLM-NPQR"
              required
            />
          </div>
          <div class="jw-field">
            <label for="register-email">邮箱</label>
            <input
              id="register-email"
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
          <label class="jw-checkbox-row register-terms">
            <input
              v-model="acceptedTerms"
              type="checkbox"
              name="accepted_terms"
              required
            />
            <span>我已阅读并同意服务条款与隐私说明，了解这是亲友邀请制内测。</span>
          </label>
          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary jw-btn-block"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在发送验证码…' : '发送邮箱验证码' }}
            </button>
          </div>
        </form>
        <p class="jw-hint">
          已有账号？<RouterLink class="jw-inline-link" to="/login">直接登录</RouterLink>
          · <RouterLink class="jw-inline-link" to="/welcome">返回欢迎页</RouterLink>
        </p>
      </template>

      <template v-else-if="step === 2">
        <p class="jw-muted register-lead">
          验证码已发送至 <strong>{{ email }}</strong>（如该邮箱可注册）。
          如果该邮箱已有账号，你会收到登录指引邮件而不是验证码。
        </p>
        <form novalidate @submit.prevent="handleVerifyOtp">
          <div class="jw-field">
            <label for="register-otp">6 位验证码</label>
            <input
              id="register-otp"
              v-model="otpCode"
              class="jw-input jw-mono register-otp-input"
              type="text"
              name="otp_code"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="6"
              placeholder="000000"
              required
            />
            <p class="jw-hint">
              验证码 10 分钟内有效。连续输错 5 次将使本次验证作废；新验证码会作废旧验证码。
            </p>
          </div>
          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在验证邮箱…' : '验证邮箱' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="busy || cooldownRemaining > 0"
              @click="handleResendOtp"
            >
              {{
                cooldownRemaining > 0
                  ? `重新发送（${cooldownRemaining} 秒）`
                  : '重新发送验证码'
              }}
            </button>
          </div>
        </form>
        <div class="jw-actions-row">
          <button
            class="jw-btn jw-btn-ghost"
            type="button"
            :disabled="busy"
            @click="handleChangeEmail"
          >
            更换邮箱重新验证
          </button>
        </div>
      </template>

      <template v-else-if="step === 3">
        <p class="jw-muted register-lead">
          为 <strong>{{ email }}</strong> 设置密码并创建账号。密码仅用于登录，不会显示或写入日志。
        </p>
        <form novalidate @submit.prevent="handleCompletePassword">
          <PasswordField
            id="register-password"
            v-model="password"
            label="密码"
            autocomplete="new-password"
            :maxlength="128"
            hint="15～128 个字符，可粘贴；不能是常见泄露密码或包含邮箱账号。"
            required
          />
          <PasswordField
            id="register-password-confirm"
            v-model="passwordConfirm"
            label="确认密码"
            autocomplete="new-password"
            :maxlength="128"
            required
          />
          <div class="jw-field">
            <label for="register-device-name">设备名称（可选）</label>
            <input
              id="register-device-name"
              v-model="deviceName"
              class="jw-input"
              type="text"
              name="device_name"
              autocomplete="off"
              maxlength="120"
              placeholder="例如：家用电脑"
            />
          </div>
          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="busy"
            >
              {{ busy ? '正在创建账号…' : '创建账号并继续' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="busy"
              @click="handleRestartRegistration"
            >
              更换邮箱/重新验证
            </button>
          </div>
        </form>
      </template>

      <template v-else-if="step === 4">
        <p class="jw-muted register-lead">
          选择你想关注的地域与新闻分类，可跳过；人物与话题搜索将在后续任务开放。新账号默认选中三地和原有 8 类，新增 6 类默认不选。
        </p>

        <p
          v-if="onboardingLoading"
          class="register-loading"
          role="status"
          aria-live="polite"
        >
          正在加载分类与偏好…
        </p>

        <template v-else-if="onboardingLoadError">
          <p class="jw-error" role="alert">{{ onboardingLoadError }}</p>
          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="button"
              @click="enterOnboarding"
            >
              重新加载
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              @click="handleSkipFollows"
            >
              跳过此步
            </button>
          </div>
        </template>

        <form
          v-else-if="taxonomy"
          novalidate
          @submit.prevent="handleSaveFollows"
        >
          <fieldset class="region-picker">
            <legend>关注地域</legend>
            <div class="region-grid">
              <label
                v-for="region in taxonomy.regions"
                :key="region.key"
                class="region-item"
              >
                <input
                  v-model="selectedRegions"
                  type="checkbox"
                  :value="region.key"
                />
                <span>
                  <strong>{{ region.label }}</strong>
                  <small>{{ region.description }}</small>
                </span>
              </label>
            </div>
          </fieldset>

          <CategoryPicker
            v-model="selectedCategories"
            :categories="taxonomy.categories"
          />

          <p class="jw-hint">
            已选 {{ selectedRegions.length }} 个地域、{{ selectedCategories.length }} 个分类。人物/话题关注将在后续搜索任务中开放。
          </p>

          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="preferencesStore.saving"
            >
              {{ preferencesStore.saving ? '正在保存偏好…' : '保存并继续' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="preferencesStore.saving"
              @click="handleSkipFollows"
            >
              跳过此步
            </button>
          </div>
        </form>
      </template>

      <template v-else-if="step === 5">
        <p class="jw-muted register-lead">
          确认你的时区与早、午、晚三次提醒时段。当前阶段只保存偏好，不会向浏览器申请通知权限；实际 Web Push 授权与真实设备提醒将在后续任务开放。
        </p>
        <form novalidate @submit.prevent="handleFinishOnboarding">
          <div class="jw-field">
            <label for="register-timezone">时区</label>
            <input
              id="register-timezone"
              v-model="timezone"
              class="jw-input"
              type="text"
              name="timezone"
              list="register-timezone-options"
              maxlength="64"
              placeholder="Asia/Shanghai"
              required
            />
            <datalist id="register-timezone-options">
              <option v-for="zone in TIMEZONE_OPTIONS" :key="zone" :value="zone" />
            </datalist>
            <p class="jw-hint">请输入合法的 IANA 时区名称，例如 Asia/Shanghai。</p>
          </div>

          <fieldset class="slot-picker">
            <legend>每日提醒时段</legend>
            <div class="slot-row">
              <label class="jw-checkbox-row">
                <input v-model="slotMorningEnabled" type="checkbox" />
                <span>早间</span>
              </label>
              <input
                v-model="slotMorning"
                class="jw-input slot-time"
                type="time"
                aria-label="早间提醒时间"
                :disabled="!slotMorningEnabled"
              />
            </div>
            <div class="slot-row">
              <label class="jw-checkbox-row">
                <input v-model="slotNoonEnabled" type="checkbox" />
                <span>午间</span>
              </label>
              <input
                v-model="slotNoon"
                class="jw-input slot-time"
                type="time"
                aria-label="午间提醒时间"
                :disabled="!slotNoonEnabled"
              />
            </div>
            <div class="slot-row">
              <label class="jw-checkbox-row">
                <input v-model="slotEveningEnabled" type="checkbox" />
                <span>晚间</span>
              </label>
              <input
                v-model="slotEvening"
                class="jw-input slot-time"
                type="time"
                aria-label="晚间提醒时间"
                :disabled="!slotEveningEnabled"
              />
            </div>
            <p class="jw-hint">早、午、晚三个时段不得相同。时区与时段保存后，下一次提醒计划计算在后续任务接入。</p>
          </fieldset>

          <div class="jw-actions-row">
            <button
              class="jw-btn jw-btn-primary"
              type="submit"
              :disabled="preferencesStore.saving"
            >
              {{ preferencesStore.saving ? '正在完成设置…' : '保存并完成' }}
            </button>
            <button
              class="jw-btn jw-btn-ghost"
              type="button"
              :disabled="preferencesStore.saving"
              @click="handleSkipOnboarding"
            >
              稍后设置，进入今日
            </button>
          </div>
        </form>
        <p class="jw-hint">
          偏好保存失败也不会阻塞使用：你可以稍后重新登录继续引导。实际通知权限尚未在本阶段申请。
        </p>
      </template>
    </section>
  </main>
</template>

<style scoped>
.register-card {
  width: min(100%, 760px);
}

.register-title {
  margin: 0;
  font-family: var(--jw-font-serif);
  font-size: clamp(1.75rem, 5vw, 2.35rem);
  letter-spacing: 0.03em;
}

.register-steps {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
  margin: 20px 0 22px;
  padding: 0;
  list-style: none;
  font-size: 0.76rem;
  color: var(--jw-muted);
}

.register-steps li {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  padding: 8px 4px;
  border-bottom: 3px solid var(--jw-line);
  text-align: center;
}

.register-steps li.current {
  border-color: var(--jw-brand);
  color: var(--jw-ink-strong);
  font-weight: 700;
}

.register-steps li.done {
  border-color: var(--jw-brand);
  color: var(--jw-brand);
}

.step-number {
  display: inline-grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border: 1px solid var(--jw-line);
  border-radius: 50%;
  font-weight: 700;
}

.register-steps li.current .step-number {
  background: var(--jw-brand);
  border-color: var(--jw-brand);
  color: #fff;
}

.register-steps li.done .step-number {
  background: var(--jw-brand-soft);
  border-color: var(--jw-brand);
}

.register-lead {
  margin: 0 0 4px;
  line-height: 1.8;
}

.register-notice {
  margin: 14px 0 0;
  padding: 10px 13px;
  border-left: 3px solid var(--jw-brand);
  border-radius: 8px;
  background: var(--jw-brand-soft);
  color: var(--jw-ink-strong);
  font-size: 0.92rem;
}

.register-terms {
  align-items: flex-start;
  line-height: 1.6;
}

.register-otp-input {
  max-width: 220px;
  font-size: 1.25rem;
  letter-spacing: 0.28em;
  text-align: center;
}

.register-loading {
  margin: 18px 0 0;
  color: var(--jw-muted);
}

.region-picker,
.slot-picker {
  margin: 18px 0 0;
  padding: 0;
  border: 0;
}

.region-picker legend,
.slot-picker legend {
  margin-bottom: 8px;
  color: var(--jw-ink-strong);
  font-size: 0.95rem;
  font-weight: 700;
}

.region-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.region-item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  min-height: var(--jw-touch);
  padding: 10px 12px;
  border: 1px solid var(--jw-line);
  border-radius: var(--jw-radius-sm);
  background: var(--jw-paper-muted);
  cursor: pointer;
}

.region-item input {
  width: 20px;
  height: 20px;
  margin-top: 2px;
  flex: 0 0 auto;
  accent-color: var(--jw-brand);
}

.region-item span {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.region-item small {
  color: var(--jw-muted);
  font-size: 0.76rem;
  line-height: 1.5;
}

.slot-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--jw-line);
}

.slot-row .jw-checkbox-row {
  margin-top: 0;
}

.slot-time {
  width: 140px;
  flex: 0 0 auto;
}

@media (max-width: 600px) {
  .register-steps {
    font-size: 0.68rem;
  }

  .region-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 740px) {
  .register-card {
    width: 100%;
  }
}
</style>
