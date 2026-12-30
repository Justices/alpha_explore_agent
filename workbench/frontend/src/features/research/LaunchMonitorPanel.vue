<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { localTime, statusLabel, workflowLabel } from '../../shared/ui/research-labels.js'
import { readLaunchHistory } from '../../shared/api/workbench.js'

const store=useWorkbenchStore()
const status=computed(()=>store.launchStatus||null)
const historyResult=ref(null),historyError=ref(''),historyBusy=ref(false),historyQuery=ref(''),historyFilter=ref(''),pageSize=ref(20)
const history=computed(()=>historyResult.value?.items||[])
let historyGeneration=0,historyController=null,historyPage=1
async function loadHistory(page=historyPage,retainVersion=false){
  if(disposed)return
  const pageVersion=retainVersion ? historyResult.value?.page_version : undefined
  historyPage=page
  const id=++historyGeneration;historyController?.abort();historyController=new AbortController()
  historyBusy.value=true;historyError.value='';historyResult.value=null
  try{const result=await readLaunchHistory({page,pageVersion,pageSize:pageSize.value,q:historyFilter.value,signal:historyController.signal});if(id===historyGeneration){historyResult.value=result;historyPage=result.page}}
  catch(e){if(id===historyGeneration&&e.name!=='AbortError'){historyError.value=e.message;if(e.code==='PAGE_CHANGED')historyPage=1}}
  finally{if(id===historyGeneration)historyBusy.value=false}
}
function changeHistorySize(size){pageSize.value=size;loadHistory(1)}
function searchHistory(){historyFilter.value=historyQuery.value.trim();loadHistory(1)}
let launchTimer=null,disposed=false
async function pollLaunch(){
  if(disposed)return
  if(!document.hidden)await store.refreshDiagnostics()
  if(!disposed)launchTimer=setTimeout(pollLaunch,2500)
}
onMounted(()=>{pollLaunch();loadHistory(1)})
watch(()=>store.refreshVersion,()=>{if(!historyBusy.value)loadHistory()})
onUnmounted(()=>{disposed=true;historyGeneration++;historyController?.abort();clearTimeout(launchTimer)})
</script>
<template>
  <StatePanel title="最近更新的任务与启动状态" :error="store.errors.launchStatus||''" :loading="store.loading&&!store.launchStatus" :empty="!store.launchStatus">
    <p v-if="status?.status==='idle'" class="notice">当前项目尚无启动记录。</p>
    <p v-else-if="status" class="notice">
      {{ workflowLabel(status) }} · 任务 {{ statusLabel(status.status) }} · 第 {{ status.generation }} 代
      {{ statusLabel(status.launch_status) }} · 待核对回测组 {{ status.pending_simulations ?? '未知' }}
    </p>
    <div class="actions">
      <ElButton :disabled="store.loading" @click="store.refreshDiagnostics()">刷新启动状态</ElButton>
      <RouterLink v-if="status?.task_id" :to="{name:'task-detail',params:{taskId:status.task_id}}">查看对应任务</RouterLink>
    </div>
    <RouterLink v-if="status?.task_id" :to="{name:'task-events',params:{taskId:status.task_id}}">查看任务日志与事件</RouterLink>
    <OnDemandDetails v-if="status?.task_id" label="当前任务与启动记录"><pre class="detail">{{ JSON.stringify(status,null,2) }}</pre></OnDemandDetails>
  </StatePanel>
  <StatePanel title="各任务的最近一次启动" :error="''" :loading="false" :empty="false">
    <form class="actions" @submit.prevent="searchHistory"><label>启动历史搜索<ElInput v-model="historyQuery" type="search" clearable maxlength="200" placeholder="Launch / Task / 工作流 / 状态" /></label><ElButton type="primary" native-type="submit" :disabled="historyBusy">搜索</ElButton><ElButton :disabled="historyBusy" @click="loadHistory()">刷新历史</ElButton></form>
    <ElAlert v-if="historyError" type="error" :closable="false" show-icon :title="historyError" />
    <p v-else-if="historyBusy" class="notice">正在读取启动历史…</p>
    <p v-else-if="historyResult && !history.length" class="notice">当前查询没有匹配的历史启动记录。</p>
    <div v-if="history.length" class="scroll"><table><thead><tr><th>任务</th><th>工作流</th><th>启动代次</th><th>任务状态</th><th>更新时间</th></tr></thead>
      <tbody><tr v-for="row in history" :key="row.launch_id">
        <td><RouterLink :to="{name:'task-detail',params:{taskId:row.task_id}}">{{ row.task_name || row.task_id.slice(0,8) }}</RouterLink></td>
        <td>{{ workflowLabel(row) }}</td>
        <td :title="row.launch_id">第 {{ row.generation }} 代 · {{ statusLabel(row.launch_status) }}</td>
        <td>{{ statusLabel(row.status) }}</td><td>{{ localTime(row.updated_at) }}</td>
      </tr></tbody></table></div>
    <PaginationControls :result="historyResult" :page-size="pageSize" :busy="historyBusy" @page="loadHistory($event,true)" @size="changeHistorySize" />
    <p class="muted">按任务更新时间排序。平台读回请到回测成果页核对。</p>
  </StatePanel>
</template>
