import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../src/App.vue'

function readyResponse(): Response {
  return {
    ok: true,
    json: async () => ({ ok: true, data: { status: 'ready' } }),
  } as unknown as Response
}

describe('App startup page', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows the brand and reports ready when the readiness check succeeds', async () => {
    const fetchMock = vi.fn().mockResolvedValue(readyResponse())
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mount(App)
    expect(wrapper.get('h1').text()).toBe('今日经纬')
    expect(wrapper.get('[role="status"]').text()).toContain('正在确认服务状态')

    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/health/ready',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('ready')
    expect(wrapper.get('[role="status"]').text()).toContain('服务已就绪')
    expect(wrapper.find('button').exists()).toBe(false)
    wrapper.unmount()
  })

  it('offers a retry after a failed check and recovers on retry', async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(readyResponse())
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mount(App)
    await flushPromises()

    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('unavailable')
    expect(wrapper.get('[role="status"]').text()).toContain('服务暂不可用')
    const retry = wrapper.get('button')
    expect(retry.text()).toBe('重新连接')

    await retry.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[role="status"]').attributes('data-status')).toBe('ready')
    expect(wrapper.find('button').exists()).toBe(false)
    wrapper.unmount()
  })
})
