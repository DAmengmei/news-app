import { describe, expect, it } from 'vitest'

import { safeNextPath } from '../../src/router/next'

describe('safeNextPath', () => {
  it('keeps same-site paths with query and hash', () => {
    expect(safeNextPath('/today')).toBe('/today')
    expect(safeNextPath('/today?edition=morning#top')).toBe('/today?edition=morning#top')
    expect(safeNextPath('/news/42?article=3&version=2')).toBe('/news/42?article=3&version=2')
  })

  it('rejects external and protocol-relative targets', () => {
    expect(safeNextPath('https://evil.example/phish')).toBe('/today')
    expect(safeNextPath('//evil.example/phish')).toBe('/today')
    expect(safeNextPath('/\\evil.example/phish')).toBe('/today')
    expect(safeNextPath('javascript:alert(1)')).toBe('/today')
    expect(safeNextPath('today')).toBe('/today')
  })

  it('rejects control characters and backslashes', () => {
    expect(safeNextPath('/today\nSet-Cookie: x=1')).toBe('/today')
    expect(safeNextPath('/\\evil')).toBe('/today')
  })

  it('does not loop back into the auth flow', () => {
    expect(safeNextPath('/login')).toBe('/today')
    expect(safeNextPath('/login?next=/today')).toBe('/today')
    expect(safeNextPath('/welcome')).toBe('/today')
    expect(safeNextPath('/totp-setup')).toBe('/today')
    expect(safeNextPath('/register')).toBe('/today')
    expect(safeNextPath('/forgot-password')).toBe('/today')
    expect(safeNextPath('/reset-password?token=secret')).toBe('/today')
    expect(safeNextPath('/login-extra')).toBe('/login-extra')
  })

  it('falls back for missing or malformed values', () => {
    expect(safeNextPath(undefined)).toBe('/today')
    expect(safeNextPath(null)).toBe('/today')
    expect(safeNextPath([])).toBe('/today')
    expect(safeNextPath(123)).toBe('/today')
  })
})
