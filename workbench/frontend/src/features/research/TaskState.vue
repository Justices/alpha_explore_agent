<script setup>
import {ElTag} from 'element-plus'
import {computed} from 'vue'
import {statusLabel} from '../../shared/ui/research-labels.js'
const props = defineProps({row:{type:Object,required:true}})
const result = computed(()=>props.row.outcome?.result_status || props.row.outcome?.status)
const processTone = computed(()=>({
  running:'success', recovering:'primary', execution_unknown:'warning', queued:'primary'
})[props.row.status] || 'info')
</script>
<template>
  <div class="task-state">
    <ElTag v-if="row.exit_confirmed" round type="info" title="已人工确认旧进程结束，缺少正式退出回执">已确认旧进程结束</ElTag>
    <ElTag v-else round :type="processTone">{{statusLabel(row.status)}}</ElTag>
    <ElTag v-if="row.stop_requested && !row.exit_confirmed" type="warning" round>已请求停止</ElTag>
    <span v-if="row.queue_blocked_reason" class="outcome error">{{ row.queue_blocked_reason }}</span>
    <span v-else class="outcome" :class="{error:['FAILED','ERROR','BLOCKED'].includes(String(result).toUpperCase())}">
      {{ result ? statusLabel(result) : '尚无结果' }}
    </span>
  </div>
</template>
<style scoped>
.task-state{display:flex;align-items:center;flex-wrap:wrap;gap:5px 8px;white-space:normal}
.outcome{font-size:13px;overflow-wrap:anywhere}
</style>
