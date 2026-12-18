<script setup>
import { ElOption, ElSelect } from 'element-plus'
import 'element-plus/es/components/select/style/css'

defineOptions({ inheritAttrs: false })
defineProps({
  label: { type: String, required: true },
  emptyLabel: String
})
// An explicit "all" choice has the value ''. It is distinct from an unset field.
const unset = [null, undefined]
</script>

<template>
  <div class="form-field">
    <span>{{ label }}</span>
    <ElSelect :aria-label="label" :empty-values="emptyLabel ? unset : undefined" v-bind="$attrs">
      <ElOption v-if="emptyLabel" value="" :label="emptyLabel" />
      <slot />
    </ElSelect>
  </div>
</template>
