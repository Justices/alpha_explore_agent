<script setup>
import { computed } from 'vue'
import { ElProgress, ElTag } from 'element-plus'
import 'element-plus/es/components/progress/style/css'
import { statusLabel, workflowLabel } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import TaskTelemetry from './TaskTelemetry.vue'
import TaskSlots from './TaskSlots.vue'
import DatasetProgress from './DatasetProgress.vue'

const props = defineProps({row:{type:Object,required:true}})
const study = computed(()=>props.row.task_kind==='prestudy')
const regular = computed(()=>props.row.workflow==='regular')
const queue = computed(()=>props.row.expression_queue)
const percent = computed(()=>{
  const {published_groups:total,read_back:done}=queue.value || {}
  return Number.isSafeInteger(total) && total>0 && Number.isSafeInteger(done) && done>=0 && done<=total
    ? Math.floor(100*done/total) : null
})
const indicators = computed(()=>[
  ['waiting','待回测'], ['submitted','已提交待读回'],
  ['unresolved','未决','warning'], ['stopped','已停止'],
  ...(!study.value ? [['qualification_pending','待资格核验','warning']] : []),
  ['budget_skipped','预算不足跳过','warning']
].filter(([key])=>queue.value?.[key]>0))
const nativeLabels = {prepared:'已准备',submitted:'已提交待读回',read_back:'已读回',stopped:'已停止或跳过',unresolved:'未决'}
</script>

<template>
  <StatePanel :title="study?'诊断进度':'运行情况'">
    <template #actions><TaskSlots :row="row"/></template>
    <dl v-if="row.task_kind!=='cognition'" class="totals" aria-label="研究进度">
      <div>
        <dt>已完成 / 已尝试批次</dt>
        <dd>{{row.batches_completed ?? '—'}} / {{row.batches_attempted ?? '—'}}</dd>
      </div>
      <div v-if="row.mode==='campaign'">
        <dt>已完成 / 可研究组合</dt>
        <dd>{{row.coverage?.completed_combinations ?? '—'}} / {{row.coverage?.eligible_combinations ?? '—'}}</dd>
      </div>
      <div v-if="row.budget?.used">
        <dt>已用回测预算 / 上限（条）</dt>
        <dd>{{row.budget.used.simulations ?? '—'}} / {{row.budget.limits?.simulations===null?'未设上限':row.budget.limits?.simulations ?? '—'}}</dd>
      </div>
    </dl>
    <template v-if="regular && queue">
      <dl class="totals queue" :aria-label="study?'诊断队列':'生产队列'">
        <div><dt>{{study?'诊断表达式':'已发布表达式'}}（条）</dt><dd>{{queue.published_expressions ?? '—'}}</dd></div>
        <div><dt>待回测（条）</dt><dd>{{queue.waiting_expressions ?? '—'}}</dd></div>
        <div>
          <dt>回测组读回</dt><dd>{{queue.read_back ?? '—'}} / {{queue.published_groups ?? '—'}}</dd>
          <ElProgress v-if="percent!=null" aria-label="回测组读回" :percentage="percent"
            :stroke-width="6" :show-text="false" color="var(--teal)"/>
        </div>
      </dl>
      <div v-if="indicators.length" class="issues">
        <ElTag v-for="[key,label,type] in indicators" :key="key" :type="type || 'info'">{{label}} {{queue[key]}} 组</ElTag>
      </div>
    </template>
    <p v-else-if="row.task_kind==='cognition'">研究状态 {{statusLabel(row.run_status)}} · 详见任务结果与事件。</p>
    <p v-else-if="regular || !Object.keys(row.native_simulations || {}).length" class="muted">暂无可展示的回测组记录。</p>
    <div v-for="(counts,workflow) in row.native_simulations" :key="workflow" class="issues">
      <strong>{{workflowLabel({workflow})}}</strong>
      <template v-for="(label,key) in nativeLabels" :key="key">
        <span v-if="counts[key]>0" :class="{'warn-text':key==='unresolved'}">{{label}} {{counts[key]}} 组</span>
      </template>
    </div>
    <TaskTelemetry :row="row"/>
    <OnDemandDetails v-if="row.campaign_id && row.subtasks_count>0" class="datasets" :label="'Dataset 进度 · '+row.subtasks_count+' 个数据集'">
      <DatasetProgress :campaign-id="row.campaign_id" :task-id="row.task_id"/>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.totals{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(176px,100%),1fr));gap:16px 0;margin:0 17px 16px;padding:14px 0;border:1px solid var(--line);border-radius:10px;background:var(--bg)}
.totals>div{padding:0 clamp(12px,2vw,26px);min-width:0;overflow-wrap:anywhere}
dt{color:var(--muted);font-size:13px}
dd{margin:5px 0 0;font-size:20px;line-height:1.2;font-weight:600;font-variant-numeric:tabular-nums}
.queue dd{color:var(--teal)}
.el-progress{margin-top:6px}
.el-progress :deep(.el-progress-bar__outer){background:var(--line)}
.issues{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px;margin:0 17px 14px;font-size:13px}
.datasets{margin:0 17px 16px}
@media(max-width:620px){
  .totals,.issues,.datasets{margin:0 12px 12px}
  dd{font-size:18px}
}
</style>
