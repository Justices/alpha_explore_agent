<script setup>
import { computed } from 'vue'
import { ElProgress, ElTag } from 'element-plus'
import 'element-plus/es/components/progress/style/css'
import { taskValue as show, workflowLabel } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import TaskTelemetry from './TaskTelemetry.vue'

const props = defineProps({row:{type:Object,required:true}})
const study = computed(()=>props.row.task_kind==='prestudy')
const queue = computed(()=>props.row.expression_queue)
const percent = computed(()=>{
  const {published_groups:total,read_back:done}=queue.value || {}
  return Number.isSafeInteger(total) && total>0 && Number.isSafeInteger(done) && done>=0 && done<=total
    ? Math.floor(100*done/total) : null
})
const indicators = computed(()=>[
  ['waiting','待执行'], ['submitted','在途'], ['unresolved','未决','warning'],
  ...(!study.value ? [['qualification_pending','待资格核验','warning']] : []),
  ['budget_skipped','预算不足跳过','warning']
].filter(([key])=>queue.value?.[key]>0))
const hasQueue = computed(()=>queue.value && (queue.value.published_groups>0 ||
  queue.value.published_expressions>0 || indicators.value.length))
</script>

<template>
  <StatePanel :title="study?'诊断进度':'运行情况'">
    <template #actions>
      <span class="muted" v-if="row.status==='queued' && row.queue_position!=null">排队第 {{row.queue_position}} 位</span>
      <span class="muted" v-else-if="row.slots>0 && row.reserved_slots!=null">已分配槽位 {{row.reserved_slots}} / {{row.slots}}</span>
    </template>
    <div v-if="hasQueue" class="readback">
      <div class="count">
        <span>{{study?'诊断表达式':'已发布表达式'}}</span>
        <strong>{{show(queue.published_expressions)}}</strong>
      </div>
      <div class="groups">
        <div class="numbers">
          <span>回测组读回</span>
          <strong>{{show(queue.read_back)}} / {{show(queue.published_groups)}}</strong>
        </div>
        <ElProgress v-if="percent!=null" aria-label="回测组读回" :percentage="percent"
          :stroke-width="8" :show-text="false" color="var(--teal)"/>
        <div v-if="indicators.length" class="indicators">
          <ElTag v-for="[key,label,type] in indicators" :key="key" :type="type || 'info'">{{label}} {{queue[key]}} 组</ElTag>
        </div>
      </div>
    </div>
    <p v-else-if="!Object.keys(row.native_simulations||{}).length" class="muted empty">
      {{row.task_kind==='alpha' || study ? '暂无回测进度' : '执行记录见日志与事件'}}
    </p>
    <div v-for="(counts,workflow) in row.native_simulations||{}" :key="workflow" class="native">
      <strong>{{workflowLabel({workflow})}}</strong>
      <span v-for="[key,label] in [['prepared','准备'],['submitted','在途'],['read_back','已读回'],['stopped','已停止'],
        ['unresolved','未决'],['unreadable','不可读取']].filter(([key])=>counts[key]>0)" :key="key"
        :class="{'warn-text':key==='unresolved'||key==='unreadable'}">{{label}} {{counts[key]}}</span>
    </div>
    <TaskTelemetry :row="row"/>
  </StatePanel>
</template>

<style scoped>
.readback{margin:0 17px 17px;display:grid;align-items:center;gap:24px;grid-template-columns:minmax(140px,18%) minmax(0,1fr);padding:16px 20px;border:1px solid var(--line);border-radius:10px;background:var(--bg)}
.count{display:grid;gap:6px;border-right:1px solid var(--line)}
.count span,.numbers span{font-size:13px;color:var(--muted)}
.count strong{font-size:26px;color:var(--teal);line-height:1.15}
.numbers{display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:10px}
strong{font-variant-numeric:tabular-nums}
.groups :deep(.el-progress-bar__outer){background:var(--line)}
.indicators,.native{display:flex;align-items:center;flex-wrap:wrap;gap:7px 12px;margin-top:12px}
.empty,.native{margin:0 17px 16px}
@media(max-width:620px){
  .readback{grid-template-columns:1fr;gap:14px;margin:0 12px 12px;padding:14px}
  .count{display:flex;align-items:center;justify-content:space-between;border-right:0}
  .count strong{font-size:21px}
}
</style>
