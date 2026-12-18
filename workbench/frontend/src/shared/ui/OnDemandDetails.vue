<script setup>
import { ref } from 'vue'
import { ElIcon } from 'element-plus'
import { ArrowRight } from '@element-plus/icons-vue'

const props = defineProps({
  label: { type: String, required: true },
  initiallyOpen: Boolean
})
const emit = defineEmits(['toggle'])
const open = ref(props.initiallyOpen)
function toggle(event) {
  open.value = event.currentTarget.open
  emit('toggle', open.value)
}
</script>
<template>
  <details :open="open" @toggle="toggle">
    <summary><ElIcon aria-hidden="true"><ArrowRight /></ElIcon>{{ label }}</summary>
    <slot v-if="open" />
  </details>
</template>

<style scoped>
summary{display:flex;align-items:baseline;gap:6px;list-style:none;overflow-wrap:anywhere;padding-block:4px}
summary::-webkit-details-marker{display:none}
summary .el-icon{font-size:12px;flex:none}
details[open]>summary .el-icon{transform:rotate(90deg)}
</style>
