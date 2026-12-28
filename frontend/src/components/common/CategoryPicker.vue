<script setup lang="ts">
import type { CategoryOption } from '../../api/preferences'

const props = defineProps<{
  categories: CategoryOption[]
  modelValue: string[]
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: string[]): void
}>()

function toggle(key: string): void {
  const next = new Set(props.modelValue)
  if (next.has(key)) {
    next.delete(key)
  } else {
    next.add(key)
  }
  emit('update:modelValue', Array.from(next))
}
</script>

<template>
  <fieldset class="category-picker">
    <legend>新闻分类</legend>
    <p class="jw-hint category-hint">带「新增」标记的分类默认不选中；可多选，也可全部不选。</p>
    <div class="category-grid">
      <label
        v-for="category in categories"
        :key="category.id"
        class="category-item"
        :for="`jw-category-${category.id}`"
      >
        <input
          :id="`jw-category-${category.id}`"
          type="checkbox"
          :checked="modelValue.includes(String(category.id))"
          @change="toggle(String(category.id))"
        />
        <span>{{ category.name_zh }}</span>
        <span v-if="!category.is_legacy" class="category-new">新增</span>
      </label>
    </div>
  </fieldset>
</template>

<style scoped>
.category-picker {
  margin: 18px 0 0;
  padding: 0;
  border: 0;
}

.category-picker legend {
  margin-bottom: 6px;
  color: var(--jw-ink-strong);
  font-size: 0.95rem;
  font-weight: 700;
}

.category-hint {
  margin: 0 0 10px;
}

.category-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.category-item {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: var(--jw-touch);
  padding: 8px 12px;
  border: 1px solid var(--jw-line);
  border-radius: var(--jw-radius-sm);
  background: var(--jw-paper-muted);
  cursor: pointer;
}

.category-item input {
  width: 20px;
  height: 20px;
  flex: 0 0 auto;
  accent-color: var(--jw-brand);
}

.category-new {
  margin-left: auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--jw-accent-soft);
  color: var(--jw-warn);
  font-size: 0.68rem;
  font-weight: 700;
}

@media (max-width: 520px) {
  .category-grid {
    grid-template-columns: 1fr;
  }
}
</style>
