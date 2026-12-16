<script setup>
import DataTable from '../../shared/ui/DataTable.vue'
import TaskTelemetry from './TaskTelemetry.vue'
import { ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import ResearchFunnelPanel from './ResearchFunnelPanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'
import { issueTaskAction, readSummary, readTaskPage } from '../../shared/api/research.js'

const store = useWorkbenchStore()
const busy = ref(false), error = ref(''), message = ref(''), summary = ref(null)
const summaryTarget=ref(null),summaryPageSize=ref(20),summaryLoading=ref(false)
const {result:taskPage,items:tasks,error:queryError,loading:queryLoading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(readTaskPage,{key:'tasks',interval:2500,canRefresh:()=>!busy.value})
watch(()=>store.refreshVersion,()=>{if(!queryLoading.value)refresh()})
function allowed(row, action) { return row.available_actions?.includes(action) === true }
function campaignId(row) { return row.summary_campaign_id || '' }
const actionLabels = {stop:'停止',recover:'恢复执行',resume:'继续研究',continue:'启用持续研究',delete:'删除本地证据'}
const confirmations = {
  stop:'向原任务发出停止请求；已发送的 Simulation 不会被撤销。确认？',
  recover:'按原任务与冻结证据恢复，不重发未知 Simulation。确认？',
  resume:'按原模型、范围和预算继续研究。确认？',
  continue:'在原 Campaign 上显式启用持续研究，保留原范围和预算。确认？',
  delete:'永久删除该任务关联的本地研究证据，不会撤销平台操作。确认？'
}
async function action(kind, row) {
  if (busy.value || !allowed(row,kind) || !row.action_launch_id) return
  if (kind === 'delete') {
    if (window.prompt('输入完整 Task ID 确认永久删除本地证据：') !== row.task_id) return
  } else if (!window.confirm(confirmations[kind])) return
  busy.value=true;error.value='';message.value=''
  try {
    const response=await issueTaskAction({action:kind,task_id:row.task_id,launch_id:row.action_launch_id})
    message.value='服务端已返回：'+(response.status||actionLabels[kind])+'；请核对实际状态。'
    await store.refresh()
  } catch(e) {
    error.value=e.message+'。结果不确定时请先核对状态，不要直接重试。'
  } finally {busy.value=false}
}
async function loadSummary(row=null,page=1) {
  if(row)summaryTarget.value=row
  const target=summaryTarget.value
  if(!target||!campaignId(target)||!target.task_id||summaryLoading.value)return
  summaryLoading.value=true;error.value=''
  try { summary.value=await readSummary(campaignId(target),target.task_id,{page,pageSize:summaryPageSize.value}) }
  catch(e) { error.value=e.message }
  finally { summaryLoading.value=false }
}
function changeSummaryPage(page){loadSummary(null,page)}
function changeSummaryPageSize(size){summaryPageSize.value=size;loadSummary(null,1)}
const taskColumns=[{"key":"c0","label":"任务类型 / ID","required":true,"class":"mono"},{"key":"c1","label":"状态 / 回执"},{"key":"c2","label":"槽位 / 在途"},{"key":"c3","label":"允许操作","required":true}]
</script>

<template>
  <StatePanel title="研究任务" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="busy||queryLoading" placeholder="Task / Launch / 工作流 / 状态" sort-label="创建时间" @search="search" @order="order" @refresh="refresh" />
    <p v-if="queryError" class="notice error" role="alert">{{ queryError }}</p>
    <p v-else-if="queryLoading && !taskPage" class="notice" role="status">正在读取任务页…</p>
    <p v-if="taskPage?.enabled === false" class="notice">监督器未启用，以下仅为持久状态快照。</p>
    <p v-if="taskPage && !tasks.length" class="notice">当前查询没有匹配的受管任务。</p>
    <DataTable v-if="tasks.length" :columns="taskColumns" :rows="tasks" row-key="task_id" layout-key="tasks" label="研究任务">
      <template #cell-c0="{row}">{{ row.workflow || '未知' }} / {{ row.task_id }}</template>
      <template #cell-c1="{row}">{{ row.status || '未知' }} <span v-if="row.stop_requested" class="tag warn">已请求停止</span>
          <span v-if="row.contract_compatible === false" class="tag warn">旧执行契约不可恢复</span>
          <div v-if="row.outcome" class="muted">{{ row.outcome.result_status || row.outcome.status || '终态待核实' }}</div></template>
      <template #cell-c2="{row}">{{ row.reserved_slots ?? '未知' }}/{{ row.slots ?? '未知' }} · {{ row.pending_simulations ?? '未知' }}</template>
      <template #cell-c3="{row}"><div class="actions">
          <a :href="'/api/tasks/' + encodeURIComponent(row.task_id) + '/status'" target="_blank" rel="noopener">详情</a>
          <a :href="'/api/tasks/' + encodeURIComponent(row.task_id) + '/events'" target="_blank" rel="noopener">事件</a>
          <button v-for="kind in (row.available_actions||[])" :key="kind" type="button"
            :disabled="busy || (kind!=='stop' && kind!=='delete' && !store.credentials?.configured)"
            @click="action(kind,row)">{{ actionLabels[kind] || kind }}</button>
          <button v-if="campaignId(row)" type="button" :disabled="busy" @click="loadSummary(row,1)">复盘</button>
        </div></template>
      <template #detail="{row}"><TaskTelemetry :row="row" /><details><summary>完整执行遥测 / 冻结证据 · {{ row.task_id }}</summary><pre class="detail">{{ JSON.stringify({expression_queue:row.expression_queue,native_simulations:row.native_simulations,pipeline_stages:row.pipeline_stages,pipeline_metrics:row.pipeline_metrics,runtime_observations:row.runtime_observations,batch_context:row.batch_context,budget:row.budget,outcome:row.outcome,recovery:row.recovery,errors:row.errors},null,2) }}</pre></details></template>
    </DataTable>
    <PaginationControls :result="taskPage" :page-size="pageSize" :busy="busy||queryLoading" @page="go" @size="resize" />
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="summaryLoading" class="notice">正在读取研究漏斗分页…</p>
    <ResearchFunnelPanel :summary="summary" :attempts-page-size="summaryPageSize" :attempts-busy="summaryLoading" @page="changeSummaryPage" @size="changeSummaryPageSize" />
    <details v-if="summary" open><summary>研究复盘（服务端证据）</summary><pre class="detail">{{ JSON.stringify(summary,null,2) }}</pre></details>
  </StatePanel>
</template>
