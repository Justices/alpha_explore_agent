<script setup>
import {ElAlert,ElEmpty,ElSkeleton} from 'element-plus'
import 'element-plus/es/components/empty/style/css'
import 'element-plus/es/components/skeleton/style/css'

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
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error"/>
    <div v-else-if="loading" role="status" class="notice">
      正在读取本地数据…
      <ElSkeleton :rows="2" aria-hidden="true"/>
    </div>
    <ElEmpty v-else-if="empty" description="暂无可展示的已记录数据。" :image-size="54"/>
    <slot v-else />
  </section>
</template>
