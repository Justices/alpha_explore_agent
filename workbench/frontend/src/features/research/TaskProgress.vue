<script setup>
import { computed } from 'vue'
import { taskValue as show } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import TaskTelemetry from './TaskTelemetry.vue'

const props = defineProps({row:{type:Object,required:true}})
const isPrestudy = computed(() => props.row.task_kind==='prestudy')
const queueStats=computed(()=>[
  ['published_expressions',isPrestudy.value?'诊断表达式':'已发布表达式'],['published_groups','总组数'],
  ['waiting','待执行组'],['submitted','提交中或在途组'],['read_back','已读回组'],
  ...(!isPrestudy.value?[['qualification_pending','待资格组']]:[]),['unresolved','未决组'],
])
</script>

<template>
  <StatePanel :title="isPrestudy?'诊断进度':'运行情况'">
    <template #actions>
      <span class="muted">已分配 {{show(row.reserved_slots)}} / {{show(row.slots)}} 个槽位<span v-if="row.status==='queued'"> · 队列位置 {{show(row.queue_position)}}</span></span>
    </template>
    <div v-if="row.expression_queue" class="stats queue-stats">
      <div v-for="[key,label] in queueStats" :key="key" class="stat">
        <span>{{label}}</span><strong>{{show(row.expression_queue[key])}}</strong>
      </div>
    </div>
    <div v-for="(counts,workflow) in row.native_simulations||{}" :key="workflow" class="native-counts">
      <h3>{{workflow}} 原生回测</h3>
      <p>准备 {{show(counts.prepared)}} · 已提交 {{show(counts.submitted)}} · 已读回 {{show(counts.read_back)}} · 未决 {{show(counts.unresolved)}}</p>
    </div>
    <TaskTelemetry :row="row"/>
    <OnDemandDetails label="阶段观测及原始证据（非完整生命周期计数）">
      <pre class="detail">{{JSON.stringify({stages:row.pipeline_stages,metrics:row.pipeline_metrics,outcome:row.outcome,recovery:row.recovery,errors:row.errors},null,2)}}</pre>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.native-counts{margin:0 17px 14px}
.queue-stats{grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:8px}
.queue-stats .stat{padding:10px 12px;border-radius:8px;background:var(--bg)}
.queue-stats strong{font-size:21px}
</style>
