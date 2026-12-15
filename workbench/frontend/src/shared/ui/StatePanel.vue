<script setup>
defineProps({
  title: { type: String, required: true },
  error: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  empty: { type: Boolean, default: false }
})
</script>

<template>
  <section class="panel">
    <div class="panel-head"><h2>{{ title }}</h2><slot name="actions" /></div>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="notice" role="status">正在读取本地数据…</p>
    <p v-else-if="empty" class="notice">暂无可展示的已记录数据。</p>
    <slot v-else />
  </section>
</template>
