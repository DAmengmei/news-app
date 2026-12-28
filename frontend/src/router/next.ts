/**
 * 仅返回站内回跳路径。拒绝外站 URL、协议相对地址、反斜杠变体以及
 * 认证流程自身页面，避免登录后跳到站外或形成回环。
 */
const BLOCKED_PATHS = [
  '/login',
  '/welcome',
  '/totp-setup',
  '/register',
  '/forgot-password',
  '/reset-password',
]

export function safeNextPath(value: unknown): string {
  const raw = Array.isArray(value) ? value[0] : value
  if (typeof raw !== 'string' || raw.length === 0) {
    return '/today'
  }
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) {
    return '/today'
  }
  // 禁止控制字符与反斜杠，进一步避免浏览器把路径解释为外站地址。
  if (/[\u0000-\u001f\u007f\\]/.test(raw)) {
    return '/today'
  }
  const pathOnly = raw.split(/[?#]/, 1)[0]
  if (BLOCKED_PATHS.some((path) => pathOnly === path || pathOnly.startsWith(`${path}/`))) {
    return '/today'
  }
  return raw
}
