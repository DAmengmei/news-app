import { expect, test } from '@playwright/test'

import {
  createInviteThroughAdminApi,
  extractResetToken,
  fetchLatestMail,
  registerMemberViaApi,
} from './helpers/api'

test('成员通过邮件重置密码并重新登录', async ({ page }) => {
  test.setTimeout(120_000)
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  const stamp = Date.now()
  const email = `e2e.reset.${stamp}@example.test`
  const oldPassword = 'E2E-Reset-Old-Password-2026!'
  const newPassword = 'E2E-Reset-New-Password-2026!'
  const inviteCode = await createInviteThroughAdminApi(
    `e2e-password-reset-${stamp}`,
  )
  await registerMemberViaApi({
    inviteCode,
    email,
    password: oldPassword,
  })

  await page.goto('/login')
  await page.getByRole('link', { name: '忘记密码？', exact: true }).click()
  await expect(page).toHaveURL(/\/forgot-password$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '找回密码' }),
  ).toBeVisible()

  const unknownEmail = `e2e.unknown.${stamp}@example.test`
  await page.getByLabel('邮箱', { exact: true }).fill(unknownEmail)
  await page.getByRole('button', { name: '发送重置邮件' }).click()
  await expect(page.getByRole('status')).toContainText('如该邮箱可用')
  await expect(page.getByLabel('邮箱', { exact: true })).toHaveCount(0)

  await page.goto('/forgot-password')
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByRole('button', { name: '发送重置邮件' }).click()
  await expect(page.getByRole('status')).toContainText('如该邮箱可用')

  const resetMail = await fetchLatestMail(page.request, {
    to: email,
    category: 'email_security',
  })
  expect(resetMail).not.toBeNull()
  expect(resetMail!.subject).toContain('重置密码')
  const token = extractResetToken(resetMail!.body)
  const resetPath = `/reset-password?token=${encodeURIComponent(token)}`

  await page.goto(resetPath)
  await expect(
    page.getByRole('heading', { level: 1, name: '重置密码' }),
  ).toBeVisible()
  await expect(page.getByLabel('新密码', { exact: true })).toBeVisible()
  // 打开链接（以及刷新）只做只读验链，不消费、不修改密码。
  await page.reload()
  await expect(page.getByLabel('新密码', { exact: true })).toBeVisible()

  await page.getByLabel('新密码', { exact: true }).fill(newPassword)
  await page.getByLabel('确认新密码', { exact: true }).fill(newPassword + 'x')
  await page.getByRole('button', { name: '确认重置密码' }).click()
  await expect(page.getByRole('alert')).toContainText('两次输入的新密码不一致')
  await expect(page.getByLabel('新密码', { exact: true })).toBeVisible()

  await page.getByLabel('确认新密码', { exact: true }).fill(newPassword)
  await page.getByRole('button', { name: '确认重置密码' }).click()
  await expect(page.getByRole('status')).toContainText('密码已重置')
  await expect(page.getByLabel('新密码', { exact: true })).toHaveCount(0)

  // 同一链接在提交成功后不能再使用。
  await page.goto(resetPath)
  await expect(page.getByText(/已经使用过/)).toBeVisible()

  await page.goto('/login')
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(oldPassword)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('登录信息不正确')
  await page.getByLabel('密码', { exact: true }).fill(newPassword)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await expect(page.locator('.sidebar')).toContainText(email)
  expect(pageErrors).toEqual([])
})
