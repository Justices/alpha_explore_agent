<script setup>
import {computed} from 'vue'
import {scopeLabel, workflowLabel} from '../../shared/ui/research-labels.js'
const props = defineProps({row:{type:Object,required:true}})
const scope = computed(()=>props.row.task_scope || {})
const subject = computed(()=>{
  const s = scope.value
  if (s.dataset_ids?.length>1) return s.dataset_ids[0]+' 等 '+s.dataset_ids.length+' 个数据集'
  return s.alpha_id || s.dataset_ids?.[0] || s.category
})
const subtitle = computed(()=>[
  props.row.task_name || subject.value ? workflowLabel(props.row) : '',
  props.row.task_name ? subject.value : '', scopeLabel(scope.value)
].filter(Boolean).join(' · '))
</script>

<template>
  <div class="task-name">
    <div class="title"><strong>{{ row.task_name || subject || workflowLabel(row) }}</strong><slot /></div>
    <span class="muted">{{ subtitle }}</span>
  </div>
</template>

<style scoped>
.task-name{display:grid;gap:3px;overflow-wrap:anywhere;white-space:normal;min-width:0}
.title{display:flex;gap:5px;align-items:center;min-width:0}
.task-name>span{font-size:12px}
</style>
