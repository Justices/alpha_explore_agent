<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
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
const events=computed(()=>Array.isArray(status.value?.events)?status.value.events:[])
let launchTimer=null,disposed=false
async function pollLaunch(){
  if(disposed)return
  if(!document.hidden)await store.refreshDiagnostics()
  if(!disposed)launchTimer=setTimeout(pollLaunch,2500)
}
function label(value){return value===null||value===undefined||value===''?'—':String(value)}
onMounted(()=>{pollLaunch();loadHistory(1)})
watch(()=>store.refreshVersion,()=>{if(!historyBusy.value)loadHistory()})
onUnmounted(()=>{disposed=true;historyGeneration++;historyController?.abort();clearTimeout(launchTimer)})
</script>
<template>
  <StatePanel title="本地启动状态 · 执行日志与历史" :error="store.errors.launchStatus||''" :loading="store.loading&&!store.launchStatus" :empty="!store.launchStatus">
    <p class="notice">旧版启动状态、执行事件和启动历史已并入研究工作区。这里仅回读本地 Agent 状态，不代表平台 Simulation 已完成。</p>
    <p v-if="status" class="notice">状态 {{ status.status }} · 工作流 {{ status.workflow||'未知' }} · Launch {{ status.launch_id||'—' }} · Task {{ status.task_id||'—' }} · PID {{ status.child_pid??'—' }} · 平台待核对 {{ status.platform_pending_count??'未知' }}</p>
    <div class="actions">
      <ElButton :disabled="store.loading" @click="store.refreshDiagnostics()">刷新启动状态</ElButton>
      <RouterLink v-if="status?.task_id" :to="{name:'task-detail',params:{taskId:status.task_id}}">查看对应任务</RouterLink>
    </div>
    <OnDemandDetails v-if="events.length" initially-open :label="'执行事件（' + events.length + '）'">
      <ol><li v-for="(event,index) in events" :key="event.time||index">{{ label(event.time) }} · {{ label(event.message) }}</li></ol>
    </OnDemandDetails>
    <OnDemandDetails label="当前启动完整回执"><pre class="detail">{{ JSON.stringify(status,null,2) }}</pre></OnDemandDetails>
  </StatePanel>
  <StatePanel title="启动历史" :error="''" :loading="false" :empty="false">
    <form class="actions" @submit.prevent="searchHistory"><label>启动历史搜索<ElInput v-model="historyQuery" type="search" clearable maxlength="200" placeholder="Launch / Task / 工作流 / 状态" /></label><ElButton type="primary" native-type="submit" :disabled="historyBusy">搜索</ElButton><ElButton :disabled="historyBusy" @click="loadHistory()">刷新历史</ElButton></form>
    <ElAlert v-if="historyError" type="error" :closable="false" show-icon :title="historyError" />
    <p v-else-if="historyBusy" class="notice">正在读取启动历史…</p>
    <p v-else-if="historyResult && !history.length" class="notice">当前查询没有匹配的历史启动记录。</p>
    <div v-if="history.length" class="scroll"><table><thead><tr><th>Launch ID</th><th>工作流</th><th>状态</th><th>时间</th></tr></thead>
      <tbody><tr v-for="(row,index) in history" :key="row.launch_id||row.id||index">
        <td class="mono">{{ row.launch_id||row.id||'—' }}</td><td>{{ row.workflow||row.request?.workflow||'未知' }}</td>
        <td>{{ row.status||'未知' }}</td><td>{{ row.updated_at||row.started_at||row.created_at||'—' }}</td>
      </tr></tbody></table></div>
    <PaginationControls :result="historyResult" :page-size="pageSize" :busy="historyBusy" @page="loadHistory($event,true)" @size="changeHistorySize" />
    <p class="muted">按本地当前记录排序；新任务启动或删除可能改变后续页，点击刷新核对。</p>
  </StatePanel>
</template>
