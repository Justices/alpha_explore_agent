<script setup>
defineProps({
  label: { type: String, default: '操作栏' },
  variant: { type: String, default: 'floating' } // 'floating' | 'docked'
})
</script>

<template>
  <div class="sticky-action-bar" :class="'sticky-action-bar--' + variant" role="region" :aria-label="label">
    <div class="sticky-action-bar__summary"><slot name="summary" /></div>
    <div class="sticky-action-bar__actions"><slot /></div>
  </div>
</template>

<style scoped>
.sticky-action-bar {
  position: sticky;
  bottom: 12px;
  z-index: 3;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 12px 16px;
  margin-top: 12px;
  background: color-mix(in srgb, var(--bg-elevated) 95%, transparent);
  backdrop-filter: blur(8px);
  border: 1px solid var(--border-accent);
  border-radius: var(--radius-lg);
  box-shadow: 0 8px 28px rgb(4 9 17 / 48%);
}
.sticky-action-bar--docked {
  bottom: 0;
  margin: 0;
  border-radius: 0 0 var(--radius-lg) var(--radius-lg);
  border-width: 1px 0 0;
  border-color: var(--border-subtle);
  box-shadow: 0 -6px 20px rgb(4 9 17 / 32%);
}
.sticky-action-bar__summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  min-width: 0;
  font-size: 13px;
  color: var(--text-regular);
}
.sticky-action-bar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.sticky-action-bar__actions :deep(.el-button) {
  margin: 0;
}
@media (max-width: 680px) {
  .sticky-action-bar {
    position: static;
    padding: 10px 12px;
    box-shadow: none;
  }
  .sticky-action-bar__actions {
    width: 100%;
  }
}
</style>
