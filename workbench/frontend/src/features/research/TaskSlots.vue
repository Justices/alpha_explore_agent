<script setup>
import { computed } from 'vue'

const props = defineProps({row:{type:Object,required:true}})
const reservation = computed(() => {
  const {launch_status, reserved_slots} = props.row
  if (['exited','isolated','cancelled'].includes(launch_status)) return '本次执行已关闭'
  if (launch_status === 'queued') return '排队待分配'
  return reserved_slots == null ? '分配待核对' : '已分配 '+reserved_slots+' 槽'
})
</script>

<template>
  <span class="reservation" aria-label="回测槽位">
    <template v-if="row.slots===0">无需回测槽位</template>
    <template v-else>{{reservation}} · 申请 {{row.slots ?? '—'}} 槽</template>
  </span>
</template>

<style scoped>
.reservation{font-size:13px;color:var(--muted);white-space:normal;overflow-wrap:anywhere}
</style>
