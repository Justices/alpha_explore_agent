<script setup>
import { onMounted, ref } from 'vue'
import { ElButton, ElSegmented } from 'element-plus'
import 'element-plus/es/components/segmented/style/css'
import { readSummary } from '../../shared/api/research.js'
import { useLatestRead } from '../../shared/state/useLatestRead.js'
import { statusLabel } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import PrestudyResultsPanel from './PrestudyResultsPanel.vue'
import ResearchFunnelPanel from './ResearchFunnelPanel.vue'

const props = defineProps({row:{type:Object,required:true}})
const evidenceType = ref('campaign')
const types = [{label:'Campaign 与复盘',value:'campaign'},{label:'原生优化分支',value:'native'}]
const {result:summary,loading,error,read} = useLatestRead()
const pageSize = ref(20)
function refresh(page=1,size=pageSize.value) {
  const pageVersion = pageSize.value===size && page!==1 ? summary.value?.research_attempts_page?.page_version : undefined
  pageSize.value=size
  return read(signal=>readSummary(props.row.research_id,props.row.task_id,{signal,page,pageSize:size,pageVersion}))
}
onMounted(() => {
  if (['case','batch'].includes(props.row.mode)) refresh()
})
</script>

<template>
  <PrestudyResultsPanel v-if="row.task_kind==='prestudy'" :task-id="row.task_id" :scope="row.task_scope"/>
  <template v-else-if="row.task_kind==='alpha'">
    <div class="actions evidence-actions">
      <ElSegmented v-if="row.mode==='campaign'" v-model="evidenceType" :options="types" aria-label="研究证据类型"/>
      <RouterLink :to="{name:'simulation-results',query:{task_id:row.task_id}}">查看本任务回测成果</RouterLink>
    </div>
    <CampaignsPanel v-if="row.mode==='campaign' && evidenceType==='campaign'" :task-id="row.task_id"/>
    <StatePanel v-else-if="['case','batch'].includes(row.mode)" title="研究批次" :loading="loading" :error="error">
      <template #actions><ElButton :disabled="loading" @click="refresh()">刷新批次</ElButton></template>
      <ResearchFunnelPanel :summary="summary" :attempts-page-size="pageSize" :attempts-busy="loading"
        @page="refresh($event)" @size="refresh(1,$event)"/>
    </StatePanel>
    <ResearchEvidencePanel v-else :task-id="row.task_id"/>
  </template>
  <StatePanel v-else-if="row.task_kind==='cognition'" title="认知证据">
    <p>研究状态 {{statusLabel(row.run_status)}}</p>
    <template v-if="row.publication">
      <p>发布状态 {{statusLabel(row.publication.publication_outcome)}} · 可用 {{row.publication.usable ?? '—'}} 项 · 冲突 {{row.publication.conflicts ?? '—'}} 项</p>
      <OnDemandDetails label="逐项发布结果"><pre class="detail">{{JSON.stringify(row.publication,null,2)}}</pre></OnDemandDetails>
    </template>
    <p v-else-if="row.workflow==='research_cognition'">没有可读取的发布回执。</p>
    <p v-if="row.workflow==='data_cognition'"><RouterLink to="/data-intelligence">查看数据画像</RouterLink></p>
    <p v-else-if="row.workflow==='research_cognition'"><RouterLink to="/intelligence">查看研究知识</RouterLink></p>
  </StatePanel>
  <StatePanel v-else title="任务结果">
    <p>研究状态 {{statusLabel(row.run_status)}}</p>
  </StatePanel>
</template>

<style scoped>
.evidence-actions{margin-bottom:14px;gap:12px 20px}
.evidence-actions .el-segmented{--el-segmented-item-selected-color:#06241f;--el-segmented-bg-color:#1c2b40;min-height:36px}
</style>
