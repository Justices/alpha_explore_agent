<script setup>
import {ElTag} from 'element-plus'
import {computed} from 'vue'
import {statusLabel} from '../../shared/ui/research-labels.js'
const props = defineProps({row:{type:Object,required:true}})
const result = computed(()=>props.row.run_status)
const processTone = computed(()=>({
  running:'success', recovering:'primary', execution_unknown:'warning', queued:'primary'
})[props.row.status] || 'info')
</script>
<template>
  <div class="task-state">
    <ElTag round :type="processTone">{{statusLabel(row.status)}}</ElTag>
    <ElTag v-if="row.stop_requested_at" type="warning" round :title="row.stop_requested_at">已请求停止</ElTag>
    <span v-if="row.queue_blocked_reason" class="outcome error">{{ row.queue_blocked_reason }}</span>
    <span v-if="result && result!==row.status" class="outcome"
      :class="{error:['failed','blocked','unresolved'].includes(result)}">研究{{statusLabel(result)}}</span>
    <span v-if="row.pending_groups>0" class="outcome warn-text">平台待核对 {{row.pending_groups}} 组</span>
    <span v-else-if="row.pending_groups==null && row.slots>0" class="outcome warn-text">平台占用待核对</span>
  </div>
</template>
<style scoped>
.task-state{display:flex;align-items:center;flex-wrap:wrap;gap:5px 8px;white-space:normal}
.outcome{font-size:13px;overflow-wrap:anywhere}
</style>
