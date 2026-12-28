<script setup lang="ts">
import { computed, ref } from 'vue'

const props = defineProps<{
  id: string
  label: string
  modelValue: string
  name?: string
  autocomplete?: string
  placeholder?: string
  minlength?: number
  maxlength?: number
  required?: boolean
  disabled?: boolean
  hint?: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: string): void
}>()

const visible = ref(false)
const hintId = computed(() => `${props.id}-hint`)
const inputType = computed(() => (visible.value ? 'text' : 'password'))

function onInput(event: Event): void {
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}
</script>

<template>
  <div class="jw-field password-field">
    <label :for="id">{{ label }}</label>
    <div class="password-input-row">
      <input
        :id="id"
        class="jw-input"
        :type="inputType"
        :name="name || id"
        :value="modelValue"
        :autocomplete="autocomplete || 'new-password'"
        :placeholder="placeholder"
        :minlength="minlength"
        :maxlength="maxlength"
        :required="required"
        :disabled="disabled"
        autocapitalize="off"
        spellcheck="false"
        :aria-describedby="hint ? hintId : undefined"
        @input="onInput"
      />
      <button
        class="password-toggle"
        type="button"
        :aria-label="visible ? '隐藏密码' : '显示密码'"
        :aria-pressed="visible"
        :aria-controls="id"
        :disabled="disabled"
        @click="visible = !visible"
      >
        {{ visible ? '隐藏' : '显示' }}
      </button>
    </div>
    <p v-if="hint" :id="hintId" class="jw-hint password-hint">{{ hint }}</p>
  </div>
</template>

<style scoped>
.password-input-row {
  position: relative;
  display: flex;
  align-items: center;
}

.password-input-row .jw-input {
  padding-right: 76px;
}

.password-toggle {
  position: absolute;
  right: 4px;
  min-width: 64px;
  min-height: 40px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--jw-brand);
  font-size: 0.84rem;
  font-weight: 700;
}

.password-toggle:hover:not(:disabled) {
  background: var(--jw-brand-soft);
}

.password-hint {
  margin-top: 6px;
}
</style>
