<script setup>
import { ref } from 'vue'
import { ElButton, ElIcon } from 'element-plus'
import { Check, CopyDocument } from '@element-plus/icons-vue'
import { notifyError, notifySuccess } from './notify.js'

const props = defineProps({
  value: { type: [String, Number], required: true },
  display: { type: String, default: '' },
  label: { type: String, default: '复制' },
  mono: { type: Boolean, default: true },
  iconOnly: { type: Boolean, default: false }
})

const copied = ref(false)
let resetTimer = null

function fallbackCopy(text) {
  const input = document.createElement('textarea')
  input.value = text
  input.setAttribute('readonly', '')
  input.style.position = 'fixed'
  input.style.opacity = '0'
  document.body.appendChild(input)
  input.select()
  const ok = document.execCommand('copy')
  document.body.removeChild(input)
  if (!ok) throw new Error('复制失败')
}

async function copy() {
  const text = String(props.value ?? '')
  if (!text) return
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else fallbackCopy(text)
    copied.value = true
    notifySuccess('已复制到剪贴板')
    clearTimeout(resetTimer)
    resetTimer = setTimeout(() => { copied.value = false }, 1600)
  } catch {
    notifyError('复制失败，请手动选择复制')
  }
}
</script>

<template>
  <span class="copy-text" :class="{ mono }">
    <span v-if="!iconOnly" class="copy-value" :title="String(value)">{{ display || value }}</span>
    <ElButton text circle size="small" class="copy-btn" :title="label" :aria-label="label" @click.stop="copy">
      <ElIcon aria-hidden="true">
        <Check v-if="copied" />
        <CopyDocument v-else />
      </ElIcon>
    </ElButton>
  </span>
</template>

<style scoped>
.copy-text {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  max-width: 100%;
  min-width: 0;
  vertical-align: middle;
}
.copy-value {
  overflow-wrap: anywhere;
  min-width: 0;
}
.copy-btn {
  width: 24px;
  height: 24px;
  min-height: 24px;
  padding: 0;
  color: var(--text-secondary);
  flex: none;
}
.copy-btn:hover {
  color: var(--color-primary);
}
</style>
