<script setup>
import { ElAlert, ElButton, ElCheckbox, ElTag } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { RouterLink } from 'vue-router'
import 'element-plus/es/components/checkbox/style/css'
import {computed,ref,watch} from 'vue'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {localTime,scopeLabel,statusLabel,workflowLabel} from '../../shared/ui/research-labels.js'
import {useRoute} from 'vue-router'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {readSimulationPage} from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
const route=useRoute()
const taskId=typeof route.query.task_id==='string'?route.query.task_id:undefined
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readSimulationPage({...args,taskId}),{key:taskId?'':'simulation-results'})
const store=useWorkbenchStore()
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
const selection=ref([])
const eligibleKeys=computed(()=>items.value.filter(row=>row.evidence_status==='VERIFIED_LOCAL_READBACK').map(row=>row.id))
function toggle(row){
  if(row.evidence_status!=='VERIFIED_LOCAL_READBACK')return
  if(selection.value.includes(row.id))selection.value=selection.value.filter(id=>id!==row.id)
  else if(selection.value.length<4)selection.value=[...selection.value,row.id]
}
const columns=[
  {key:'compare',label:'对比'},
  {key:'identity',label:'Alpha / 批次',required:true},
  {key:'status',label:'回测状态',required:true},
  {key:'scope',label:'研究范围'},
  {key:'sharpe',label:'Sharpe'}, {key:'fitness',label:'Fitness'}, {key:'turnover',label:'Turnover'},
  {key:'owner',label:'来源'}, {key:'updated_at',label:'本地时间'}
]
const evidenceLabels = {
  VERIFIED_LOCAL_READBACK:'本地已核验', READBACK_UNVERIFIED:'读回未核验', INTENT_ONLY:'尚未读回'
}
</script>
<template>
  <StatePanel :title="taskId?'本次任务的回测':'回测记录'">
    <template #actions>
      <RouterLink v-if="taskId" to="/results/simulations">返回全部回测</RouterLink>
      <ElButton v-if="selection.length" :tag="RouterLink" type="primary" :to="{name:'compare',query:{simulation:selection}}">对比所选 {{selection.length}}/4</ElButton>
      <RouterLink v-else to="/compare">指标对比</RouterLink>
    </template>
    <p>仅包含本地记录的回测，不含字段诊断。可选最多 4 条已核验结果对比，候选与优选资格另行审核。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Alpha、任务编号、批次或状态" sort-label="更新时间" @search="search" @order="order" @refresh="refresh"/>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="'回测记录读取失败。' + (result?'已有结果可能过期。':'') + error" />
    <p v-if="loading&&!result" role="status">正在读取回测记录…</p>
    <p v-if="result?.excluded_mock_roots">已排除 {{result.excluded_mock_roots}} 个离线模拟工作区。</p>
    <p v-if="result&&!result.scan_complete" class="warn-text">有 {{result.unreadable_count??'未知'}} 项记录无法读取。当前总数只包括已读取的部分。</p>
    <p v-if="result&&result.total===0">{{query?'没有匹配的回测，请调整搜索条件。':'暂未找到本地回测记录。'}}</p>
    <BulkSelection :keys="eligibleKeys" :selected="selection" :limit="4" :busy="loading" @select-page="selection=mergeSelection(selection,eligibleKeys,4)||selection" @deselect-page="selection=removeSelectionKeys(selection,eligibleKeys)" @clear="selection=[]"/>
    <DataTable v-if="items.length" stack-on-mobile :columns="columns" :rows="items" row-key="id" layout-key="simulation-results" label="回测成果">
      <template #cell-compare="{row}">
        <ElCheckbox v-if="row.evidence_status==='VERIFIED_LOCAL_READBACK'" :model-value="selection.includes(row.id)"
          :disabled="selection.length>=4&&!selection.includes(row.id)" :aria-label="'选择 '+row.alpha_id+' 对比'" @change="toggle(row)"/>
      </template>
      <template #cell-identity="{row}">
        <OnDemandDetails class="batch" :label="row.alpha_id||'查看批次'">
          <p>批次 {{row.batch_id||'未知'}}</p><p>{{row.status}} · {{row.evidence_status}}</p>
          <p>记录编号 {{row.id}}</p>
        </OnDemandDetails>
      </template>
      <template #cell-status="{row}">
        <ElTag round :type="row.evidence_status==='VERIFIED_LOCAL_READBACK'?'success':'warning'">{{statusLabel(row.status)}}</ElTag>
        <div class="muted">{{evidenceLabels[row.evidence_status]||'核验状态未知'}}</div>
      </template>
      <template #cell-scope="{row}"><div>{{scopeLabel(row)}}<div class="muted">{{workflowLabel(row)}}</div></div></template>
      <template v-for="metric in ['sharpe','fitness','turnover']" :key="metric" #[`cell-${metric}`]="{row}">
        {{row.evidence_status==='VERIFIED_LOCAL_READBACK' ? row.metrics?.[metric]??'—' : '—'}}
      </template>
      <template #cell-owner="{row}"><RouterLink v-if="row.task_id" :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink><span v-else :title="row.owner_status">归属待核对</span></template>
      <template #cell-updated_at="{row}"><span :title="row.updated_at">{{localTime(row.updated_at)}}</span></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
  </StatePanel>
</template>
<style scoped>
.batch{margin:0}
.batch :deep(summary){color:var(--teal);font-weight:600}
.batch p{white-space:normal;overflow-wrap:anywhere;max-width:210px;font-size:12px}
.muted{font-size:12px;margin-top:2px}
</style>
