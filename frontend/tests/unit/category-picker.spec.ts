import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import CategoryPicker from '../../src/components/common/CategoryPicker.vue'

const categories = [
  { id: 1, code: 'tech', name_zh: '科技', is_legacy: true, sort_order: 1 },
  { id: 9, code: 'security', name_zh: '国际关系与安全', is_legacy: false, sort_order: 9 },
]

describe('CategoryPicker', () => {
  it('marks new categories and emits a toggled selection', async () => {
    const wrapper = mount(CategoryPicker, {
      props: { categories, modelValue: ['1'] },
    })
    expect(wrapper.text()).toContain('新增')
    const inputs = wrapper.findAll('input[type="checkbox"]')
    expect(inputs).toHaveLength(2)
    expect((inputs[0].element as HTMLInputElement).checked).toBe(true)
    expect((inputs[1].element as HTMLInputElement).checked).toBe(false)

    await inputs[1].setValue(true)
    expect(wrapper.emitted('update:modelValue')).toEqual([[['1', '9']]])

    await inputs[0].setValue(false)
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([[]])
  })
})
