<script setup>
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
const store=useWorkbenchStore()
const busy=ref(false),actionError=ref(''),actionMessage=ref('')
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(readRuntimePage,{key:'runtime-evidence',interval:30000,canRefresh:()=>!busy.value})
const rows=computed(()=>items.value.flatMap(item=>researchEvidenceRows({[item.kind]:[item.record]}).map(row=>({...row,key:row.key+':'+(item.record.task_id||'')+':'+(item.record.path||'')}))))
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
function detail(row){return JSON.stringify({details:row.details,references:row.refs},null,2)}
async function recover(row){
  if(busy.value||!row.recoverable)return
  if(!window.confirm('按原任务和冻结的 Simulation Intent 核对平台回执；不会重新发起 Simulation。确认继续？'))return
  busy.value=true;actionError.value='';actionMessage.value=''
  try{
    const result=await issueResearchAction({action:row.recoveryAction,id:row.simulationIntentRef,workflow:row.workflow,...(row.taskId?{task_id:row.taskId}:{})})
    actionMessage.value='回执核对请求已受理：'+(result.status||'状态待核实')
    await store.refresh()
  }catch(e){actionError.value=e.message+'。请先回读任务与原回执，不要直接重发。'}
  finally{busy.value=false}
}
</script>
<template>
  <p v-if="actionMessage" class="notice" role="status">{{ actionMessage }}</p>
  <p v-if="actionError" class="notice error" role="alert">{{ actionError }}</p>
  <StatePanel title="Super / Optimization 执行证据与回执恢复" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="loading||busy" placeholder="研究 ID / Alpha / Task / 状态 / Region" sort-label="更新时间" @search="search" @order="order" @refresh="refresh" />
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="loading&&!result" class="notice">正在读取执行证据页…</p>
    <p class="notice">此处展示 Agent 已保存的运行、来源快照和候选分支证据。指标变化不代表审核通过；Simulation 与 Alpha 提交标记按原记录显示，未知保持未记录。</p>
    <p v-if="result&&!rows.length" class="notice">当前查询没有匹配的 Super / Optimization 执行证据。</p>
    <div v-if="rows.length" class="scroll research-evidence-table"><table>
      <thead><tr><th>类型 / ID</th><th>来源 Alpha</th><th>执行状态</th><th>Candidate / Preferred</th><th>策略</th><th>候选 Alpha</th><th>范围</th><th>符合范围 Alpha</th><th>未解决</th><th>目标 / 改动</th><th>Simulation</th><th>Alpha 提交</th><th>来源完整性</th><th>Sharpe</th><th>Fitness</th><th>Turnover</th><th>Returns</th><th>Drawdown</th><th>Margin</th><th>Weight</th><th>恢复</th></tr></thead>
      <tbody>
        <template v-for="row in rows" :key="row.key">
          <tr>
            <td>{{ row.kind }}<div class="mono muted">{{ row.id }}</div></td>
            <td class="mono">{{ row.sourceAlphaId }}</td><td>{{ row.status }}</td>
            <td>{{ row.candidateStatus }} / {{ row.preferredStatus }}</td><td>{{ row.policyStatus }}</td>
            <td class="mono">{{ row.candidateAlphaId }}</td><td>{{ row.scope }}</td>
            <td>{{ row.eligibleAlphaCount }}</td><td>{{ row.unresolvedCount }}</td>
            <td class="wrap">{{ row.objective }}<div class="muted">{{ row.changes }}</div></td>
            <td>{{ row.simulationInvoked }}</td><td>{{ row.submissionInvoked }}</td>
            <td>{{ row.sourceUnchanged }}</td><td>{{ row.sharpe }}</td><td>{{ row.fitness }}</td>
            <td>{{ row.turnover }}</td><td>{{ row.returns }}</td><td>{{ row.drawdown }}</td>
            <td>{{ row.margin }}</td><td>{{ row.weight }}</td><td>{{ row.recoveryStatus }} <button v-if="row.recoverable" type="button" :disabled="busy" @click="recover(row)">{{ row.recoveryAction==='adopt'?'接管回执':'核对回执' }}</button></td>
          </tr>
          <tr><td colspan="21"><details><summary>展开 {{ row.kind }} · 原始证据引用与执行详情（{{ row.refs.length }} 项引用）</summary><pre class="detail">{{ detail(row) }}</pre></details></td></tr>
        </template>
      </tbody>
    </table></div>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading||busy" @page="go" @size="resize" />
  </StatePanel>
</template>
