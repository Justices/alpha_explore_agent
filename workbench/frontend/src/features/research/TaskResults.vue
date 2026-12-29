<script setup>
import { onMounted, ref } from 'vue'
import { ElButton, ElSegmented } from 'element-plus'
import 'element-plus/es/components/segmented/style/css'
import { readTaskEvidence } from '../../shared/api/research.js'
import { useLatestRead } from '../../shared/state/useLatestRead.js'
import { statusLabel, taskValue as show } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import PrestudyResultsPanel from './PrestudyResultsPanel.vue'

const props = defineProps({row:{type:Object,required:true}})
const evidenceType = ref('campaign')
const types = [{label:'Campaign 与复盘',value:'campaign'},{label:'原生优化分支',value:'native'}]
const {result:evidence,loading,error,read} = useLatestRead()
function refresh() {
  return read(signal=>readTaskEvidence(props.row.task_id,{signal,overview:true}))
}
onMounted(() => {
  if (props.row.task_kind==='cognition') refresh()
})
</script>

<template>
  <PrestudyResultsPanel v-if="row.task_kind==='prestudy'" :task-id="row.task_id"/>
  <template v-else-if="row.task_kind==='alpha'">
    <div class="actions evidence-actions">
      <ElSegmented v-if="row.workflow==='regular'" v-model="evidenceType" :options="types" aria-label="研究证据类型"/>
      <RouterLink :to="{name:'simulation-results',query:{task_id:row.task_id}}">查看本任务回测成果</RouterLink>
    </div>
    <CampaignsPanel v-if="row.workflow==='regular' && evidenceType==='campaign'" :task-id="row.task_id"/>
    <ResearchEvidencePanel v-else :task-id="row.task_id"/>
  </template>
  <StatePanel v-else-if="row.task_kind==='cognition'" title="认知证据" :loading="loading" :error="error">
    <template #actions><ElButton @click="refresh" :disabled="loading">刷新研究证据</ElButton></template>
    <p v-if="!evidence">尚无可读取的认知证据。</p>
    <p v-if="evidence">认知结果：{{show(evidence.result_status ?? evidence.publication?.publication_outcome)}} · 目录：{{show(evidence.catalog_status)}}</p>
    <template v-if="evidence?.profile_plan">
      <p>数据画像 · {{evidence.profile_plan.mode}} · 已处理 {{evidence.profile_plan.processed}} / {{evidence.profile_plan.planned}} · {{evidence.profile_plan.state}}</p>
      <p>目标 {{evidence.profile_plan.targets_total}} · 规则样本 {{evidence.profile_plan.sample_count}} · 计划 {{evidence.profile_plan.plan_id}}</p>
      <p v-if="evidence.profile_plan.missing_partitions?.length">未读取 {{evidence.profile_plan.missing_partitions.join('、')}}</p>
      <template v-if="evidence.result">
        <p>{{evidence.result.status}} · 模型调用 {{evidence.result.model_calls}} 次 · 已报告 {{evidence.result.reported_tokens}} token · 用量不明 {{evidence.result.unknown_usage_attempts}} 次 · 预算 {{evidence.result.budget_status}}</p>
        <p>复用 {{evidence.result.reused}} · 换绑 {{evidence.result.rebound}} · 冲突 {{evidence.result.conflict}} · 不可用 {{evidence.result.unavailable}} · 失败 {{evidence.result.failed}} · 阻塞 {{evidence.result.blocked}} · 预算待处理 {{evidence.result.pending}}</p>
        <p v-if="evidence.result.semantic_total">语义评估 {{evidence.result.semantic_evaluated}} / {{evidence.result.semantic_total}} · 推断可用 {{evidence.result.semantic_usable}} / {{evidence.result.semantic_total}} · 未知 {{evidence.result.unknown}}</p>
      </template>
      <p v-if="evidence.result?.coverage">已归类 {{evidence.result.coverage.classified}} / {{evidence.result.coverage.total}} · 未分类 {{evidence.result.coverage.unclassified}} · 冲突 {{evidence.result.coverage.conflicting}}</p>
    </template>
    <p v-if="row.workflow==='data_cognition'"><RouterLink to="/data-intelligence">查看数据画像</RouterLink></p>
    <p v-else-if="row.workflow==='research_cognition'"><RouterLink to="/intelligence">查看研究知识</RouterLink></p>
    <OnDemandDetails v-if="evidence" label="原始研究证据"><pre class="detail">{{JSON.stringify(evidence,null,2)}}</pre></OnDemandDetails>
  </StatePanel>
  <StatePanel v-else title="任务结果">
    <p>任务结果 {{statusLabel(row.outcome?.result_status||row.outcome?.status)}}</p>
    <OnDemandDetails label="原始回执"><pre class="detail">{{JSON.stringify(row.outcome,null,2)}}</pre></OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.evidence-actions{margin-bottom:14px;gap:12px 20px}
.evidence-actions .el-segmented{--el-segmented-item-selected-color:#06241f;--el-segmented-bg-color:#1c2b40;min-height:36px}
</style>
