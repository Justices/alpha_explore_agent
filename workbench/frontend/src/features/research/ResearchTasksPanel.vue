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
import { issueTaskAction, issueResearchAction, readSummary, readTaskPage } from '../../shared/api/research.js'
import { makeDeleteResearchAction } from './requests.js'

const store = useWorkbenchStore()
const busy = ref(false), error = ref(''), message = ref(''), summary = ref(null)
const summaryTarget=ref(null),summaryPageSize=ref(20),summaryLoading=ref(false)
const {result:taskPage,items:tasks,error:queryError,loading:queryLoading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(readTaskPage,{key:'tasks',interval:2500,canRefresh:()=>!busy.value})
watch(()=>store.refreshVersion,()=>{if(!queryLoading.value)refresh()})
const active = new Set(['queued', 'running', 'recovering', 'execution_unknown'])
const cognitionWorkflows = new Set(['data_cognition','research_cognition'])
function isRecoverable(row) {
  if (row.contract_compatible === false) return false
  if (cognitionWorkflows.has(row.workflow)) {
    return ['exited','execution_unknown','cancelled'].includes(row.status) &&
      row.outcome?.exit_code !== 0 &&
      !['CONFLICT','PARTIAL'].includes(row.outcome?.result_status)
  }
  return ['regular','super','optimization'].includes(row.workflow) &&
    (row.workflow !== 'regular' || !campaignId(row)) &&
    ['exited','execution_unknown'].includes(row.status)
}
function campaignId(row) { return row.outcome?.campaign_id || row.campaign_id || '' }
function canResume(row) {
  return row.workflow === 'regular' && row.contract_compatible !== false &&
    ['exited','execution_unknown'].includes(row.status) && !!campaignId(row) &&
    !!row.models?.lead && !!row.models?.executor
}
async function action(kind, row = null) {
  if (busy.value) return
  let request, execute
  if (kind === 'stop') {
    if (!row?.task_id || !active.has(row.status) || row.stop_requested) return
    const cognition=['data_cognition','research_cognition'].includes(row.workflow)
    if (!window.confirm(cognition?'向原认知任务发出停止信号；该任务不使用 Simulation 槽位。确认？':'向原任务发出停止信号；已有 Simulation 仍可能需要平台回执核对。确认？')) return
    request = {action:'stop',task_id:row.task_id}; execute = issueTaskAction
  } else if (kind === 'recover') {
    if (!isRecoverable(row) || !store.credentials?.configured) return
    const cognition=['data_cognition','research_cognition'].includes(row.workflow)
    const campaign = row.workflow === 'regular' && !!campaignId(row)
    const target = cognition ? row.task_id : window.prompt(campaign ? '填写原 Campaign ID' : '填写原 Simulation Intent 绝对路径',
      campaign ? campaignId(row) : row.outcome?.simulation_intent_ref || '')
    if (!target?.trim() || !window.confirm(cognition
      ?'按原 task_id、原始命令、原模型选择及冻结目录恢复认知任务；不启动 Simulation。确认？'
      :'按原任务与原证据恢复/核对，不重发未知 Simulation。确认？')) return
    request = {action:'recover',task_id:row.task_id,workflow:row.workflow,target:target.trim()}; execute = issueTaskAction
  } else if (kind === 'resume') {
    if (!canResume(row) || !store.credentials?.configured) return
    if (!row.models?.lead || !row.models?.executor) { error.value = '缺少原任务模型快照，不能安全续跑'; return }
    if (!window.confirm('继续原 Regular Campaign？必须保持 Lead=' + row.models.lead + '、Executor=' + row.models.executor + ' 和原固定范围。')) return
    request = {action:'resume',id:campaignId(row),task_id:row.task_id,
      lead:row.models.lead,executor:row.models.executor}; execute = issueResearchAction
  } else if (kind === 'delete') {
    if (!row || !campaignId(row) || !row.task_id || active.has(row.status)) return
    const confirmId = window.prompt('永久删除本地研究日志、结果与恢复文件；不会取消已发送的 BRAIN 操作。输入 Campaign ID 以确认：')
    if (confirmId !== campaignId(row)) return
    request = makeDeleteResearchAction(row); execute = issueResearchAction
  } else if (kind === 'resume-queue') {
    if (!store.credentials?.configured || !window.confirm('恢复还未启动的任务队列？')) return
    request = {action:kind}; execute = issueTaskAction
  } else return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const response = await execute(request)
    message.value = '请求已由本地服务接受：' + (response.status || kind) + '；请通过回读核对实际状态。'
    await store.refresh()
  } catch(e) {
    error.value = e.message + '。结果不确定时请核对任务状态，不要直接重试非幂等操作。'
  } finally { busy.value = false }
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
  <StatePanel title="任务监督器 / 公共槽位" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="busy||queryLoading" placeholder="Task / Launch / 工作流 / 状态" sort-label="创建时间" @search="search" @order="order" @refresh="refresh" />
    <p v-if="queryError" class="notice error" role="alert">{{ queryError }}</p>
    <p v-else-if="queryLoading && !taskPage" class="notice" role="status">正在读取任务页…</p>
    <p class="notice">已分配 {{ taskPage?.scheduler?.reserved ?? '未知' }}/{{ taskPage?.scheduler?.limit ?? '未知' }} 槽位 · 平台在途 {{ taskPage?.platform?.pending ?? '未知' }} · 可分配 {{ taskPage?.scheduler?.effective_available ?? '未知' }}。</p>
    <div v-if="taskPage?.queue_paused" class="notice warn-text">当前待启动队列已暂停。
      <button :disabled="busy || !store.credentials?.configured" @click="action('resume-queue')">恢复任务队列</button>
    </div>
    <p v-if="taskPage?.enabled === false" class="notice">监督器未启用，以下仅为持久状态快照。</p>
    <p v-if="taskPage && !tasks.length" class="notice">当前查询没有匹配的受管任务。</p>
    <DataTable v-if="tasks.length" :columns="taskColumns" :rows="tasks" row-key="task_id" layout-key="tasks" label="任务监督器">
      <template #cell-c0="{row}">{{ row.workflow || '未知' }} / {{ row.task_id }}</template>
      <template #cell-c1="{row}">{{ row.status || '未知' }} <span v-if="row.stop_requested" class="tag warn">已请求停止</span>
          <span v-if="row.contract_compatible === false" class="tag warn">旧执行契约不可恢复</span>
          <div v-if="row.outcome" class="muted">{{ row.outcome.result_status || row.outcome.status || '终态待核实' }}</div></template>
      <template #cell-c2="{row}">{{ row.reserved_slots ?? '未知' }}/{{ row.slots ?? '未知' }} · {{ row.pending_simulations ?? '未知' }}</template>
      <template #cell-c3="{row}"><div class="actions">
          <a :href="'/api/tasks/' + encodeURIComponent(row.task_id) + '/status'" target="_blank" rel="noopener">详情</a>
          <a :href="'/api/tasks/' + encodeURIComponent(row.task_id) + '/events'" target="_blank" rel="noopener">事件</a>
          <button v-if="active.has(row.status)" type="button" :disabled="busy || row.stop_requested" @click="action('stop',row)">停止</button>
          <button v-if="isRecoverable(row)" type="button" :disabled="busy || !store.credentials?.configured" @click="action('recover',row)">{{ ['data_cognition','research_cognition'].includes(row.workflow)?'恢复认知任务':'回执恢复' }}</button>
          <button v-if="canResume(row)" type="button" :disabled="busy || !store.credentials?.configured" @click="action('resume',row)">续跑 Regular</button>
          <button v-if="row.workflow==='regular' && !active.has(row.status) && campaignId(row)" type="button" :disabled="busy" @click="loadSummary(row,1)">复盘</button>
          <button v-if="row.workflow==='regular' && !active.has(row.status) && campaignId(row)" type="button" :disabled="busy" @click="action('delete',row)">删除本地证据</button>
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
