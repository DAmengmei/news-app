import { RouterLinkStub, flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import Welcome from '../../src/views/AuthViews/Welcome.vue'

function readyResponse(): Response {
  return {
    ok: true,
    json: async () => ({ ok: true, data: { status: 'ready' } }),
  } as unknown as Response
}

function mountWelcome() {
  return mount(Welcome, {
    global: {
      stubs: { RouterLink: RouterLinkStub },
    },
  })
}

function findRetry(wrapper: ReturnType<typeof mountWelcome>) {
  return wrapper.findAll('button').find((button) => button.text() === '重新连接')
}

describe('Welcome page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows the brand and reports ready when the readiness check succeeds', async () => {
    const fetchMock = vi.fn().mockResolvedValue(readyResponse())
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mountWelcome()
    expect(wrapper.get('h1').text()).toBe('今日经纬')
    expect(wrapper.get('[role="status"]').text()).toContain('正在确认服务状态')

    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/health/ready',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('ready')
    expect(wrapper.get('[role="status"]').text()).toContain('服务已就绪')
    expect(findRetry(wrapper)).toBeUndefined()
    expect(wrapper.text()).toContain('输入邀请码注册')
    const linkTargets = wrapper
      .findAllComponents(RouterLinkStub)
      .map((link) => link.props('to'))
    expect(linkTargets).toContain('/login')
    expect(linkTargets).toContain('/register')
    wrapper.unmount()
  })

  it('offers a retry after a failed check and recovers on retry', async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(readyResponse())
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mountWelcome()
    await flushPromises()

    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('unavailable')
    expect(wrapper.get('[role="status"]').text()).toContain('服务暂不可用')
    const retry = findRetry(wrapper)
    expect(retry).toBeDefined()

    await retry!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('ready')
    expect(findRetry(wrapper)).toBeUndefined()
    wrapper.unmount()
  })
})
