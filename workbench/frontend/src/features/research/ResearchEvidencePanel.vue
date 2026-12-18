<script setup>
import { ElAlert, ElButton } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { issueResearchAction,readRuntimePage } from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { ref } from 'vue'
import { researchEvidenceRows } from './research-evidence.js'
import './research-evidence.css'
const props=defineProps({taskId:{type:String,default:''}})
const store=useWorkbenchStore()
const busy=ref(false),actionError=ref(''),actionMessage=ref('')
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readRuntimePage({...args,taskId:props.taskId||undefined,owner:props.taskId?'all':'unassigned'}),{key:props.taskId?'':'unassigned-runtime-evidence',interval:30000,canRefresh:()=>!busy.value})
const rows=computed(()=>items.value.flatMap(item=>researchEvidenceRows({[item.kind]:[item.record]}).map(row=>({...row,key:row.key+':'+(item.record.task_id||'')+':'+(item.record.path||'')}))))
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
function detail(row){return JSON.stringify({details:row.details,references:row.refs},null,2)}
async function recover(row){
  if(props.taskId||busy.value||!row.recoverable||row.taskId)return
  if(!window.confirm('按原任务和冻结的 Simulation Intent 核对平台回执；不会重新发起 Simulation。确认继续？'))return
  busy.value=true;actionError.value='';actionMessage.value=''
  try{
    const result=await issueResearchAction({action:row.recoveryAction,id:row.simulationIntentRef,workflow:row.workflow,...(row.taskId?{task_id:row.taskId}:{})})
    actionMessage.value='回执核对请求已受理：'+(result.status||'状态待核实')
    await store.refresh()
  }catch(e){actionError.value=e.message+'。请先回读任务与原回执，不要直接重发。'}
  finally{busy.value=false}
}
const runtimeColumns=[{"key":"c0","label":"类型 / ID","required":true},{"key":"c1","label":"来源 Alpha","class":"mono"},{"key":"c2","label":"执行状态"},{"key":"c3","label":"Candidate / Preferred"},{"key":"c4","hiddenByDefault":true,"label":"策略"},{"key":"c5","label":"候选 Alpha","class":"mono"},{"key":"c6","label":"范围"},{"key":"c7","hiddenByDefault":true,"label":"符合范围 Alpha"},{"key":"c8","label":"未解决"},{"key":"c9","hiddenByDefault":true,"label":"目标 / 改动","class":"wrap"},{"key":"c10","hiddenByDefault":true,"label":"Simulation"},{"key":"c11","hiddenByDefault":true,"label":"Alpha 提交"},{"key":"c12","hiddenByDefault":true,"label":"来源完整性"},{"key":"c13","label":"Sharpe"},{"key":"c14","label":"Fitness"},{"key":"c15","hiddenByDefault":true,"label":"Turnover"},{"key":"c16","hiddenByDefault":true,"label":"Returns"},{"key":"c17","hiddenByDefault":true,"label":"Drawdown"},{"key":"c18","hiddenByDefault":true,"label":"Margin"},{"key":"c19","hiddenByDefault":true,"label":"Weight"},{"key":"c20","label":"恢复","required":true}]
</script>
<template>
  <p v-if="actionMessage" class="notice" role="status">{{ actionMessage }}</p>
  <ElAlert v-if="actionError" type="error" :closable="false" show-icon :title="actionError" />
  <StatePanel :title="props.taskId?'原生 Super / Optimization 执行证据':'未归属原生执行证据'" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="loading||busy" placeholder="研究 ID / Alpha / Task / 状态 / Region" sort-label="更新时间" @search="search" @order="order" @refresh="refresh" />
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="loading&&!result" class="notice">正在读取执行证据页…</p>
    <p class="notice">此处展示 Agent 已保存的运行、来源快照和候选分支证据。指标变化不代表审核通过；Simulation 与 Alpha 提交标记按原记录显示，未知保持未记录。</p>
    <p v-if="result&&!rows.length" class="notice">当前查询没有匹配的 Super / Optimization 执行证据。</p>
    <DataTable v-if="rows.length" :columns="runtimeColumns" :rows="rows" row-key="key" layout-key="runtime" label="执行证据">
      <template #cell-c0="{row}">{{ row.kind }}<div class="mono muted" :title="row.id">{{ String(row.id).slice(0,8) }}</div></template>
      <template #cell-c1="{row}">{{ row.sourceAlphaId }}</template>
      <template #cell-c2="{row}">{{ row.status }}</template>
      <template #cell-c3="{row}">{{ row.candidateStatus }} / {{ row.preferredStatus }}</template>
      <template #cell-c4="{row}">{{ row.policyStatus }}</template>
      <template #cell-c5="{row}">{{ row.candidateAlphaId }}</template>
      <template #cell-c6="{row}">{{ row.scope }}</template>
      <template #cell-c7="{row}">{{ row.eligibleAlphaCount }}</template>
      <template #cell-c8="{row}">{{ row.unresolvedCount }}</template>
      <template #cell-c9="{row}">{{ row.objective }}<div class="muted">{{ row.changes }}</div></template>
      <template #cell-c10="{row}">{{ row.simulationInvoked }}</template>
      <template #cell-c11="{row}">{{ row.submissionInvoked }}</template>
      <template #cell-c12="{row}">{{ row.sourceUnchanged }}</template>
      <template #cell-c13="{row}">{{ row.sharpe }}</template>
      <template #cell-c14="{row}">{{ row.fitness }}</template>
      <template #cell-c15="{row}">{{ row.turnover }}</template>
      <template #cell-c16="{row}">{{ row.returns }}</template>
      <template #cell-c17="{row}">{{ row.drawdown }}</template>
      <template #cell-c18="{row}">{{ row.margin }}</template>
      <template #cell-c19="{row}">{{ row.weight }}</template>
      <template #cell-c20="{row}">{{ row.recoveryStatus }} <RouterLink v-if="row.taskId&&!props.taskId" :to="{name:'task-detail',params:{taskId:row.taskId}}">查看任务</RouterLink><ElButton v-else-if="!props.taskId&&row.recoverable&&!row.taskId" :disabled="busy" @click="recover(row)">接管未归属回执</ElButton></template>
      <template #detail="{row}"><OnDemandDetails :label="'查看运行编号与证据（'+row.refs.length+' 项引用）'"><p class="mono wrap">{{row.id}}</p><pre class="detail">{{ detail(row) }}</pre></OnDemandDetails></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading||busy" @page="go" @size="resize" />
  </StatePanel>
</template>
