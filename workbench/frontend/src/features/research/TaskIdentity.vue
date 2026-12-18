<script setup>
import {computed} from 'vue'
import {scopeLabel, workflowLabel} from '../../shared/ui/research-labels.js'
const props = defineProps({row:{type:Object,required:true}})
const scope = computed(()=>props.row.task_scope || {})
const subject = computed(()=>scope.value.alpha_id || scope.value.dataset || scope.value.category)
</script>

<template>
  <div class="task-name">
    <strong>{{ subject || workflowLabel(row) }}</strong>
    <span class="muted">{{ subject ? workflowLabel(row)+' · ' : '' }}{{ scopeLabel(scope) }}</span>
  </div>
</template>

<style scoped>
.task-name{display:grid;gap:3px;overflow-wrap:anywhere;white-space:normal}
.task-name>span{font-size:12px}
</style>
