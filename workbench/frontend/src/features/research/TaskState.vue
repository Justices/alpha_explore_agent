<script setup>
import {computed} from 'vue'
import {statusLabel} from '../../shared/ui/research-labels.js'
const props = defineProps({row:{type:Object,required:true}})
const result = computed(()=>props.row.outcome?.result_status || props.row.outcome?.status)
const processTone = computed(()=>({
  running:'good', recovering:'good', execution_unknown:'warn', queued:'queued'
})[props.row.status])
</script>
<template>
  <div class="task-state">
    <span class="tag" :class="processTone">{{ statusLabel(row.status) }}</span>
    <span v-if="row.stop_requested" class="tag warn">已请求停止</span>
    <span class="outcome" :class="{error:['FAILED','ERROR','BLOCKED'].includes(String(result).toUpperCase())}">
      {{ result ? statusLabel(result) : '尚无结果' }}
    </span>
  </div>
</template>
<style scoped>
.task-state{display:flex;align-items:center;flex-wrap:wrap;gap:5px 8px;white-space:normal}
.outcome{font-size:13px;overflow-wrap:anywhere}
.queued{color:#b0caff;background:#263d60}
</style>
