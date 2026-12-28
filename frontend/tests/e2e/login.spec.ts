import { createHmac } from 'node:crypto'

import { expect, test, type Page } from '@playwright/test'

// 仅隔离 E2E 栈使用的合成管理员；由 scripts/verify.ps1 通过受限初始化命令创建。
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? 'e2e.admin@example.test'
const ADMIN_PASSWORD =
  process.env.E2E_ADMIN_PASSWORD ?? 'Meridian-Setup-Only-2026!xQ'

function base32ToBuffer(secret: string): Buffer {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  const normalized = secret.toUpperCase().replace(/=+$/, '').replace(/\s+/g, '')
  let bits = ''
  for (const character of normalized) {
    const index = alphabet.indexOf(character)
    if (index < 0) {
      throw new Error(`invalid base32 character: ${character}`)
    }
    bits += index.toString(2).padStart(5, '0')
  }
  const bytes: number[] = []
  for (let offset = 0; offset + 8 <= bits.length; offset += 8) {
    bytes.push(Number.parseInt(bits.slice(offset, offset + 8), 2))
  }
  return Buffer.from(bytes)
}

function totpCode(secret: string, atMs: number = Date.now()): string {
  const counter = Math.floor(atMs / 1000 / 30)
  const message = Buffer.alloc(8)
  message.writeUInt32BE(Math.floor(counter / 0x100000000), 0)
  message.writeUInt32BE(counter >>> 0, 4)
  const digest = createHmac('sha1', base32ToBuffer(secret))
    .update(message)
    .digest()
  const offset = digest[digest.length - 1] & 0x0f
  const binary = digest.readUInt32BE(offset) & 0x7fffffff
  return String(binary % 1_000_000).padStart(6, '0')
}

async function submitPassword(
  page: Page,
  email: string,
  password: string,
): Promise<void> {
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
}

async function submitTotp(page: Page, code: string): Promise<void> {
  await page.getByLabel('验证码或恢复码', { exact: true }).fill(code)
  await page.getByRole('button', { name: '验证并登录', exact: true }).click()
}

async function signOutFromSidebar(page: Page): Promise<void> {
  await page.locator('.sidebar').getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
}

test('未登录访问今日会回到登录页，欢迎页可进入登录', async ({ page }) => {
  await page.goto('/today')
  await expect(page).toHaveURL(/\/login\?next=(?:%2F|\/)today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '成员登录' }),
  ).toBeVisible()

  await page.getByRole('link', { name: '返回欢迎页', exact: true }).click()
  await expect(page).toHaveURL(/\/welcome$/)
  await expect(page.getByRole('status')).toContainText('服务已就绪')

  await page.getByRole('link', { name: '成员登录', exact: true }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '成员登录' }),
  ).toBeVisible()
})

test('无效凭据只显示统一提示', async ({ page }) => {
  await page.goto('/login')
  await submitPassword(
    page,
    'missing-member@example.test',
    'Wrong-Password-For-E2E-2026!',
  )

  const alert = page.getByRole('alert')
  await expect(alert).toBeVisible()
  await expect(alert).toContainText('登录信息不正确，请重试或找回密码')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByText('账号已停用')).toHaveCount(0)
})

test('管理员首次登录完成 TOTP 绑定、恢复码单次使用并进入双端框架', async ({
  page,
}) => {
  test.setTimeout(90_000)
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  await page.goto('/login?next=https://evil.example/phish')
  await expect(
    page.getByRole('heading', { level: 1, name: '成员登录' }),
  ).toBeVisible()
  await submitPassword(page, ADMIN_EMAIL, ADMIN_PASSWORD)

  // 首次登录只能停在绑定页，不能直接进入受保护页面。
  await expect(page).toHaveURL(/\/totp-setup$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '管理员二次验证绑定' }),
  ).toBeVisible()
  await expect(page.getByRole('heading', { name: '今日简报' })).toHaveCount(0)

  await page.getByLabel('当前密码', { exact: true }).fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: '继续，生成绑定密钥' }).click()

  const secretLocator = page.getByTestId('totp-secret')
  await expect(secretLocator).toBeVisible()
  const secret = (await secretLocator.innerText()).replace(/\s+/g, '')
  expect(secret.length).toBeGreaterThanOrEqual(16)
  await expect(page.getByTestId('otpauth-uri')).toContainText('otpauth://totp/')

  await page.getByLabel('6 位动态验证码', { exact: true }).fill(totpCode(secret))
  await page.getByRole('button', { name: '确认并启用二次验证' }).click()

  const codeLocator = page.getByRole('list', { name: '一次性恢复码' }).locator('code')
  await expect(codeLocator).toHaveCount(8)
  const recoveryCodes = (await codeLocator.allInnerTexts()).map((code) => code.trim())
  expect(new Set(recoveryCodes).size).toBe(8)

  const relogin = page.getByRole('button', { name: '重新登录', exact: true })
  await expect(relogin).toBeDisabled()
  await page.getByLabel('我已妥善保存全部恢复码').check()
  await relogin.click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '成员登录' }),
  ).toBeVisible()

  // 绑定后必须重新登录并通过 TOTP；勾选保持登录应得到 30 天持久 Cookie。
  await page.getByLabel(/保持登录/).check()
  await submitPassword(page, ADMIN_EMAIL, ADMIN_PASSWORD)
  await expect(
    page.getByRole('heading', { level: 2, name: '管理员二次验证' }),
  ).toBeVisible()
  await submitTotp(page, totpCode(secret))

  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await expect(page.locator('.sidebar')).toContainText(ADMIN_EMAIL)
  await expect(page.locator('.sidebar')).toContainText('管理员')
  await expect(page.locator('.sidebar')).toContainText('二次验证已启用')

  const sideNav = page.getByRole('navigation', { name: '桌面主导航' })
  await expect(sideNav).toBeVisible()
  await expect(sideNav.getByRole('button', { name: /搜索/ })).toBeDisabled()
  await expect(sideNav.getByRole('button', { name: /关注/ })).toBeDisabled()
  await expect(sideNav.getByRole('button', { name: /收藏/ })).toBeDisabled()
  await expect(sideNav.getByRole('button', { name: /我的/ })).toBeDisabled()
  await expect(page.getByRole('navigation', { name: '移动端主导航' })).toBeHidden()

  // 同一登录态切换到移动端视口：左侧栏隐藏，底部 5 项导航出现且无横向溢出。
  const initialViewport = page.viewportSize()
  await page.setViewportSize({ width: 390, height: 844 })
  const mobileNav = page.getByRole('navigation', { name: '移动端主导航' })
  await expect(mobileNav).toBeVisible()
  await expect(page.locator('.sidebar')).toBeHidden()
  await expect(mobileNav.getByRole('link', { name: /今日/ })).toBeVisible()
  await expect(mobileNav.getByRole('button', { name: /搜索/ })).toBeDisabled()
  await expect(mobileNav.getByRole('button', { name: /我的/ })).toBeDisabled()
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }))
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth)
  await page.setViewportSize(initialViewport ?? { width: 1280, height: 720 })
  await expect(page.locator('.sidebar')).toBeVisible()

  const cookies = await page.context().cookies()
  const sessionCookie = cookies.find((cookie) => cookie.name === 'jw_sid')
  expect(sessionCookie).toBeDefined()
  expect(sessionCookie?.httpOnly).toBe(true)
  expect(sessionCookie?.secure).toBe(true)
  expect(sessionCookie?.sameSite).toBe('Lax')
  const maxAgeSeconds = (sessionCookie?.expires ?? 0) - Date.now() / 1000
  expect(maxAgeSeconds).toBeGreaterThan(29 * 24 * 3600)
  expect(maxAgeSeconds).toBeLessThanOrEqual(30 * 24 * 3600 + 5)

  // 刷新页面后应由会话恢复登录态：/auth/csrf 返回 session 并轮换令牌，再取 /me。
  await page.reload()
  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await expect(page.locator('.sidebar')).toContainText(ADMIN_EMAIL)

  await signOutFromSidebar(page)
  expect(
    (await page.context().cookies()).some((cookie) => cookie.name === 'jw_sid'),
  ).toBe(false)

  // 站外 next 不得生效；一次性恢复码首次可用。
  await page.goto('/login?next=https://evil.example/phish')
  await submitPassword(page, ADMIN_EMAIL, ADMIN_PASSWORD)
  await expect(
    page.getByRole('heading', { level: 2, name: '管理员二次验证' }),
  ).toBeVisible()
  await submitTotp(page, recoveryCodes[0])
  await expect(page).toHaveURL(/\/today$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日简报' }),
  ).toBeVisible()
  await signOutFromSidebar(page)

  // 同一枚恢复码再次使用会被拒绝。
  await submitPassword(page, ADMIN_EMAIL, ADMIN_PASSWORD)
  await expect(
    page.getByRole('heading', { level: 2, name: '管理员二次验证' }),
  ).toBeVisible()
  await submitTotp(page, recoveryCodes[0])
  await expect(page.getByRole('alert')).toContainText('验证码不正确或已失效')
  await expect(page).toHaveURL(/\/login$/)

  expect(pageErrors).toEqual([])
})
