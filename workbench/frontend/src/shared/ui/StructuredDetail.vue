<script setup>
import { computed } from 'vue'
import OnDemandDetails from './OnDemandDetails.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  raw: { default: undefined },
  rawLabel: { type: String, default: '查看原始 JSON 证据' }
})

const rows = computed(() =>
  props.items.filter(item => item && item.value !== undefined && item.value !== null && item.value !== '')
)
const rawText = computed(() => {
  if (props.raw === undefined || props.raw === null) return ''
  return typeof props.raw === 'string' ? props.raw : JSON.stringify(props.raw, null, 2)
})
</script>

<template>
  <div class="structured-detail">
    <dl v-if="rows.length" class="structured-grid">
      <div v-for="item in rows" :key="item.label" :class="{ full: item.full }">
        <dt>{{ item.label }}</dt>
        <dd :class="{ mono: item.mono, 'warn-text': item.tone === 'warning', error: item.tone === 'danger' }">
          {{ item.value }}
        </dd>
      </div>
    </dl>
    <OnDemandDetails v-if="rawText" :label="rawLabel">
      <pre class="detail">{{ rawText }}</pre>
    </OnDemandDetails>
  </div>
</template>

<style scoped>
.structured-detail {
  display: grid;
  gap: var(--space-2);
}
.structured-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
  gap: var(--space-2) var(--space-4);
  margin: 0;
  padding: var(--space-3);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: 13px;
}
.structured-grid .full {
  grid-column: 1 / -1;
}
.structured-grid dt {
  color: var(--text-secondary);
  font-size: 12px;
}
.structured-grid dd {
  margin: 2px 0 0;
  color: var(--text-primary);
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.structured-detail :deep(details) {
  margin: 0;
}
</style>
