import { existsSync, readFileSync, writeFileSync } from 'node:fs'

import { createHmac } from 'node:crypto'

export const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? 'e2e.admin@example.test'
export const ADMIN_PASSWORD =
  process.env.E2E_ADMIN_PASSWORD ?? 'Meridian-Setup-Only-2026!xQ'
export const ADMIN_TOTP_SECRET_FILE = '/tmp/jw-e2e-admin-totp-secret'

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

export function totpCode(secret: string, atMs: number = Date.now()): string {
  const counter = Math.floor(atMs / 1000 / 30)
  const message = Buffer.alloc(8)
  message.writeUInt32BE(Math.floor(counter / 0x100000000), 0)
  message.writeUInt32BE(counter >>> 0, 4)
  const digest = createHmac('sha1', base32ToBuffer(secret)).update(message).digest()
  const offset = digest[digest.length - 1] & 0x0f
  const binary = digest.readUInt32BE(offset) & 0x7fffffff
  return String(binary % 1_000_000).padStart(6, '0')
}

export function readAdminTotpSecret(): string | null {
  try {
    if (!existsSync(ADMIN_TOTP_SECRET_FILE)) {
      return null
    }
    const value = readFileSync(ADMIN_TOTP_SECRET_FILE, 'utf8').trim()
    return value || null
  } catch {
    return null
  }
}

export function writeAdminTotpSecret(secret: string): void {
  writeFileSync(ADMIN_TOTP_SECRET_FILE, secret.trim(), {
    encoding: 'utf8',
    mode: 0o600,
  })
}
