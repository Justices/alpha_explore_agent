<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { issueResearchAction } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { readLaunchHistory } from '../../shared/api/workbench.js'

const store=useWorkbenchStore()
const busy=ref(false),error=ref(''),message=ref('')
const status=computed(()=>store.launchStatus||null)
const historyResult=ref(null),historyError=ref(''),historyBusy=ref(false),historyQuery=ref(''),historyFilter=ref(''),pageSize=ref(20)
const history=computed(()=>historyResult.value?.items||[])
let historyGeneration=0,historyController=null,historyPage=1
async function loadHistory(page=historyPage){
  if(disposed)return
  historyPage=page
  const id=++historyGeneration;historyController?.abort();historyController=new AbortController()
  historyBusy.value=true;historyError.value='';historyResult.value=null
  try{const result=await readLaunchHistory({page,pageSize:pageSize.value,q:historyFilter.value,signal:historyController.signal});if(id===historyGeneration){historyResult.value=result;historyPage=result.page}}
  catch(e){if(id===historyGeneration&&e.name!=='AbortError')historyError.value=e.message}
  finally{if(id===historyGeneration)historyBusy.value=false}
}
function changeHistorySize(size){pageSize.value=size;loadHistory(1)}
function searchHistory(){historyFilter.value=historyQuery.value.trim();loadHistory(1)}
const events=computed(()=>Array.isArray(status.value?.events)?status.value.events:[])
const canStop=computed(()=>status.value?.status==='running'&&!!status.value?.launch_id&&!status.value?.stop_requested)
const canAcknowledge=computed(()=>status.value?.status==='execution_unknown'&&!!status.value?.launch_id)
let launchTimer=null,agentTimer=null,disposed=false
async function pollLaunch(){
  if(disposed)return
  await store.refreshLaunchState()
  if(!disposed)launchTimer=setTimeout(pollLaunch,2500)
}
async function pollAgent(){
  if(disposed)return
  await store.refreshAgentState()
  if(!disposed)agentTimer=setTimeout(pollAgent,status.value?.status==='running'?10000:30000)
}
async function act(action){
  if(busy.value||!status.value?.launch_id)return
  const prompt=action==='stop'
    ?'向当前本地 Agent 进程发送停止请求。已发送的平台 Simulation 仍可能需要单独核对。确认？'
    :'确认旧 Agent 与 Driver 已退出，并已核对可能未完成的平台 Simulation？此操作不证明平台回测结束，也不会重发回测。'
  if(!window.confirm(prompt))return
  busy.value=true;error.value='';message.value=''
  try{
    const result=await issueResearchAction({action,id:status.value.launch_id,task_id:status.value.task_id||null})
    message.value='操作回执：'+(result.status||'状态待核实')
    await store.refresh()
    await loadHistory()
  }catch(e){error.value=e.message+'。请刷新启动状态并核对回执，不要盲目重复操作。'}
  finally{busy.value=false}
}
function label(value){return value===null||value===undefined||value===''?'—':String(value)}
onMounted(()=>{pollLaunch();pollAgent();loadHistory(1)})
onUnmounted(()=>{disposed=true;historyGeneration++;historyController?.abort();clearTimeout(launchTimer);clearTimeout(agentTimer)})
</script>
<template>
  <StatePanel title="本地启动状态 · 执行日志与历史" :error="store.errors.launchStatus||''" :loading="store.loading&&!store.launchStatus" :empty="!store.launchStatus">
    <p class="notice">旧版启动状态、执行事件和启动历史已并入研究工作区。这里仅回读本地 Agent 状态，不代表平台 Simulation 已完成。</p>
    <p v-if="status" class="notice">状态 {{ status.status }} · 工作流 {{ status.workflow||'未知' }} · Launch {{ status.launch_id||'—' }} · Task {{ status.task_id||'—' }} · PID {{ status.child_pid??'—' }} · 平台待核对 {{ status.platform_pending_count??'未知' }}</p>
    <div class="actions">
      <button type="button" :disabled="busy||store.loading" @click="store.refresh()">刷新启动状态</button>
      <button v-if="canStop" type="button" :disabled="busy" @click="act('stop')">停止当前进程</button>
      <button v-if="canAcknowledge" type="button" :disabled="busy" @click="act('acknowledge-interrupted')">确认旧进程已结束</button>
    </div>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <details v-if="events.length" open><summary>执行事件（{{ events.length }}）</summary>
      <ol><li v-for="(event,index) in events" :key="event.time||index">{{ label(event.time) }} · {{ label(event.message) }}</li></ol>
    </details>
    <details><summary>当前启动完整回执</summary><pre class="detail">{{ JSON.stringify(status,null,2) }}</pre></details>
  </StatePanel>
  <StatePanel title="启动历史" :error="''" :loading="false" :empty="false">
    <form class="actions" @submit.prevent="searchHistory"><label>启动历史搜索<input v-model="historyQuery" type="search" maxlength="200" placeholder="Launch / Task / 工作流 / 状态" /></label><button type="submit" :disabled="historyBusy">搜索</button><button type="button" :disabled="historyBusy" @click="loadHistory()">刷新历史</button></form>
    <p v-if="historyError" class="notice error" role="alert">{{ historyError }}</p>
    <p v-else-if="historyBusy" class="notice">正在读取启动历史…</p>
    <p v-else-if="historyResult && !history.length" class="notice">当前查询没有匹配的历史启动记录。</p>
    <div v-if="history.length" class="scroll"><table><thead><tr><th>Launch ID</th><th>工作流</th><th>状态</th><th>时间</th></tr></thead>
      <tbody><tr v-for="(row,index) in history" :key="row.launch_id||row.id||index">
        <td class="mono">{{ row.launch_id||row.id||'—' }}</td><td>{{ row.workflow||row.request?.workflow||'未知' }}</td>
        <td>{{ row.status||'未知' }}</td><td>{{ row.updated_at||row.started_at||row.created_at||'—' }}</td>
      </tr></tbody></table></div>
    <PaginationControls :result="historyResult" :page-size="pageSize" :busy="historyBusy" @page="loadHistory" @size="changeHistorySize" />
    <p class="muted">按本地当前记录排序；新任务启动或删除可能改变后续页，点击刷新核对。</p>
  </StatePanel>
</template>
