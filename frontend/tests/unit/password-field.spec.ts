import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import PasswordField from '../../src/components/common/PasswordField.vue'

describe('PasswordField', () => {
  it('masks by default, emits input and toggles visibility', async () => {
    const wrapper = mount(PasswordField, {
      props: {
        id: 'test-password',
        label: '密码',
        modelValue: '',
        hint: '至少 15 个字符',
      },
    })

    const input = wrapper.get('input')
    expect(input.attributes('type')).toBe('password')
    expect(input.attributes('autocomplete')).toBe('new-password')
    expect(input.attributes('aria-describedby')).toBe('test-password-hint')

    await input.setValue('Example-Password-2026!')
    expect(wrapper.emitted('update:modelValue')).toEqual([
      ['Example-Password-2026!'],
    ])

    const toggle = wrapper.get('button')
    expect(toggle.text()).toBe('显示')
    expect(toggle.attributes('aria-label')).toBe('显示密码')
    expect(toggle.attributes('aria-pressed')).toBe('false')

    await toggle.trigger('click')
    expect(wrapper.get('input').attributes('type')).toBe('text')
    expect(toggle.text()).toBe('隐藏')
    expect(toggle.attributes('aria-label')).toBe('隐藏密码')
    expect(toggle.attributes('aria-pressed')).toBe('true')
  })
})
