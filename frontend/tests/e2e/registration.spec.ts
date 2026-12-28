import { expect, test } from '@playwright/test'

import {
  createInviteThroughAdminApi,
  ensureAdminTotpReady,
  extractOtp,
  fetchLatestMail,
  registerMemberViaApi,
} from './helpers/api'
import {
  ADMIN_EMAIL,
  ADMIN_PASSWORD,
  readAdminTotpSecret,
  totpCode,
} from './helpers/totp'

test('管理员可生成并撤销邀请码，明文只显示一次', async ({ page }) => {
  test.setTimeout(60_000)
  await ensureAdminTotpReady()
  const secret = readAdminTotpSecret()
  if (!secret) {
    throw new Error('admin TOTP secret was not prepared')
  }

  await page.goto('/login')
  await page.getByLabel('邮箱', { exact: true }).fill(ADMIN_EMAIL)
  await page.getByLabel('密码', { exact: true }).fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(
    page.getByRole('heading', { level: 2, name: '管理员二次验证' }),
  ).toBeVisible()
  await page.getByLabel('验证码或恢复码', { exact: true }).fill(totpCode(secret))
  await page.getByRole('button', { name: '验证并登录', exact: true }).click()

  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await page.locator('.sidebar').getByRole('link', { name: '邀请管理' }).click()
  await expect(page).toHaveURL(/\/admin\/invites$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '邀请管理' }),
  ).toBeVisible()

  const note = `e2e-admin-ui-${Date.now()}`
  await page.getByLabel(/备注（可选/).fill(note)
  await page.getByRole('button', { name: '生成 48 小时邀请码' }).click()
  const codeLocator = page.getByTestId('invite-code')
  await expect(codeLocator).toBeVisible()
  const code = (await codeLocator.innerText()).trim()
  expect(code).toMatch(/^[A-Z2-9]{4}(?:-[A-Z2-9]{4}){3}$/)
  const prefix = code.replace(/-/g, '').slice(0, 6)
  const item = page.locator('.invite-item', { hasText: note })
  await expect(item).toContainText(prefix)
  await expect(item.locator('.invite-status')).toHaveText('有效')

  await page.reload()
  await expect(
    page.getByRole('heading', { level: 1, name: '邀请管理' }),
  ).toBeVisible()
  await expect(page.getByTestId('invite-code')).toHaveCount(0)
  await expect(item).toContainText(prefix)
  await item.getByRole('button', { name: '撤销邀请码' }).click()
  await expect(item.locator('.invite-status')).toHaveText('已撤销')
  await expect(item.getByRole('button', { name: '撤销邀请码' })).toHaveCount(0)
})

test('受邀成员完成五步注册并进入受保护的今日页', async ({ page }) => {
  test.setTimeout(120_000)
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  const inviteCode = await createInviteThroughAdminApi(
    `e2e-registration-${Date.now()}`,
  )
  const stamp = Date.now()
  const email = `e2e.register.${stamp}@example.test`
  const password = 'E2E-Registration-Passphrase-2026!'

  await page.goto('/register')
  await expect(
    page.getByRole('heading', { level: 1, name: '受邀注册' }),
  ).toBeVisible()
  await page.getByLabel('邀请码', { exact: true }).fill(inviteCode)
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel(/我已阅读并同意/).check()
  await page.getByRole('button', { name: '发送邮箱验证码' }).click()

  await expect(
    page.getByRole('heading', { level: 1, name: '受邀注册' }),
  ).toBeVisible()
  await expect(page.getByLabel('6 位验证码', { exact: true })).toBeVisible()
  const mail = await fetchLatestMail(page.request, {
    to: email,
    category: 'email_otp',
  })
  expect(mail).not.toBeNull()
  await expect(page.getByRole('button', { name: /重新发送/ })).toBeDisabled()
  await page.getByLabel('6 位验证码', { exact: true }).fill(extractOtp(mail!.body))
  await page.getByRole('button', { name: '验证邮箱' }).click()

  await expect(page.getByLabel('确认密码', { exact: true })).toBeVisible()
  await page.reload()
  await expect(
    page.getByRole('heading', { level: 1, name: '受邀注册' }),
  ).toBeVisible()
  await expect(page.getByLabel('密码', { exact: true })).toBeVisible()
  await expect(page.getByLabel('确认密码', { exact: true })).toBeVisible()

  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByLabel('确认密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '创建账号并继续' }).click()

  await expect(
    page.getByRole('heading', { level: 1, name: '完善简报设置' }),
  ).toBeVisible()
  await expect(page.getByText('关注地域')).toBeVisible()
  const newCategory = page.getByRole('checkbox', { name: /国际关系与安全/ })
  await expect(newCategory).toBeVisible()
  await expect(newCategory).not.toBeChecked()
  await expect(page.getByRole('checkbox', { name: /科技/ })).toBeChecked()
  await newCategory.check()
  await page.getByRole('button', { name: '保存并继续' }).click()

  await expect(page.getByLabel('时区', { exact: true })).toBeVisible()
  await expect(page.getByLabel('时区', { exact: true })).toHaveValue(
    'Asia/Shanghai',
  )
  await expect(page.getByLabel('早间提醒时间')).toHaveValue('07:30')
  await page.getByRole('button', { name: '保存并完成' }).click()

  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await expect(page.locator('.sidebar')).toContainText(email)

  await page.locator('.sidebar').getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await expect(page.locator('.sidebar')).toContainText(email)
  expect(pageErrors).toEqual([])
})

test('偏好保存失败仍可进入今日，下次登录继续引导', async ({ page }) => {
  test.setTimeout(120_000)
  const inviteCode = await createInviteThroughAdminApi(
    `e2e-onboarding-resume-${Date.now()}`,
  )
  const stamp = Date.now()
  const email = `e2e.resume.${stamp}@example.test`
  const password = 'E2E-Resume-Onboarding-2026!'
  await registerMemberViaApi({
    inviteCode,
    email,
    password,
    completeOnboarding: false,
  })

  await page.goto('/login')
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(/\/register/)
  await expect(
    page.getByRole('heading', { level: 1, name: '完善简报设置' }),
  ).toBeVisible()
  await expect(page.getByText('关注地域')).toBeVisible()

  await page.route('**/api/v1/me/preferences', async (route) => {
    if (route.request().method() === 'PUT') {
      await route.abort()
    } else {
      await route.continue()
    }
  })
  await page.getByRole('button', { name: '保存并继续' }).click()
  await expect(page.getByRole('alert')).toContainText(/网络连接失败|请求失败/)
  await expect(
    page.getByRole('heading', { level: 1, name: '完善简报设置' }),
  ).toBeVisible()
  await page.unroute('**/api/v1/me/preferences')

  await page.getByRole('button', { name: '跳过此步' }).click()
  await expect(page.getByLabel('时区', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '稍后设置，进入今日' }).click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()

  await page.locator('.sidebar').getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(/\/register/)
  await expect(
    page.getByRole('heading', { level: 1, name: '完善简报设置' }),
  ).toBeVisible()
  await expect(page.getByText('关注地域')).toBeVisible()
  await page.getByRole('button', { name: '保存并继续' }).click()
  await expect(page.getByLabel('时区', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '保存并完成' }).click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(page.locator('.sidebar')).toContainText(email)
})
