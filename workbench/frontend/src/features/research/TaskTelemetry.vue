<script setup>
import {computed} from 'vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {telemetrySummary} from './task-telemetry.js'
const props=defineProps({row:{type:Object,required:true}})
const stats=computed(()=>telemetrySummary(props.row))
</script>
<template>
  <OnDemandDetails v-if="stats.length" :label="'模型用量'+(row.model_usage.calls!=null?' · 调用 '+row.model_usage.calls+' 次':'')" class="telemetry">
    <dl>
      <div v-for="[label,value] in stats" :key="label">
        <dt>{{label}}</dt><dd>{{value.toLocaleString('zh-CN')}}</dd>
      </div>
    </dl>
    <small class="muted">按整个任务累计，Token 只统计已报告的用量。</small>
    <p v-if="row.model_usage.incomplete_usage>0" class="warn-text">部分调用缺少用量记录，已报告值不代表全部消耗。</p>
  </OnDemandDetails>
</template>
<style scoped>
.telemetry{margin:0 17px 14px;font-size:13px}
dl{display:flex;flex-wrap:wrap;gap:8px 24px;margin:10px 0}
dl div{display:flex;gap:8px}
dt{color:var(--muted)}
dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
</style>
