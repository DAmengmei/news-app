import { expect, test } from '@playwright/test'

test('启动页经同源网关加载并确认后端就绪', async ({ page, baseURL }) => {
  const requestedOrigins = new Set<string>()
  const pageErrors: string[] = []
  page.on('request', (request) => {
    requestedOrigins.add(new URL(request.url()).origin)
  })
  page.on('pageerror', (error) => {
    pageErrors.push(error.message)
  })

  const response = await page.goto('/')
  expect(response?.status()).toBe(200)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日经纬' }),
  ).toBeVisible()
  await expect(page.getByRole('status')).toContainText('服务已就绪')

  expect(pageErrors).toEqual([])
  expect(requestedOrigins.size).toBe(1)
  expect([...requestedOrigins][0]).toBe(
    new URL(baseURL ?? 'https://localhost:8443').origin,
  )

  const ready = await page.request.get('/api/v1/health/ready')
  expect(ready.status()).toBe(200)
  expect(await ready.json()).toMatchObject({
    ok: true,
    data: { status: 'ready', database: 'ok' },
  })

  const headers = ready.headers()
  const csp = headers['content-security-policy'] ?? ''
  expect(csp).toContain("default-src 'self'")
  expect(csp).toContain("script-src 'self'")
  expect(csp).toContain("frame-ancestors 'none'")
  expect(headers['x-content-type-options']).toBe('nosniff')
  expect(headers['x-frame-options']).toBe('DENY')
  expect(headers['strict-transport-security']).toContain('max-age=31536000')
})

test('SPA 回退：直接访问站内路径返回应用页面', async ({ page }) => {
  const response = await page.goto('/today')
  expect(response?.status()).toBe(200)
  await expect(
    page.getByRole('heading', { level: 1, name: '今日经纬' }),
  ).toBeVisible()
  await expect(page.getByRole('status')).toContainText('服务已就绪')
})

test.describe('移动端视口', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('启动页不产生横向溢出', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByRole('status')).toContainText('服务已就绪')
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }))
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth)
    await expect(
      page.getByRole('heading', { level: 1, name: '今日经纬' }),
    ).toBeVisible()
  })
})
