<script setup>
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, reactive, ref, watch, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { getValue } from '../compare/compare.js'
import {resultRows} from '../compare/result-rows.js'
import {readAlphaPage} from '../../shared/api/alpha-results.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {recallQuery,rememberQuery} from '../../shared/state/query-memory.js'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import './candidates.css'

const store=useWorkbenchStore(),router=useRouter()
const defaults={query:'',region:'',workflow:'',status:'',minSharpe:'',minFitness:'',maxTurnover:'',maxDrawdown:'',metric:'',minMetric:'',maxMetric:''}
const filters=reactive(recallQuery('candidate-filters',{...defaults}))
const selected=ref(recallQuery('candidate-selection',[])),error=ref('')
const agentQuery=usePagedQuery(args=>readAlphaPage('agent',{...args,filters:{...filters}}),{key:'candidate-agent',initialDirection:'asc'})
const manualQuery=usePagedQuery(args=>readAlphaPage('manual',{...args,filters:{...filters}}),{key:'candidate-manual',initialDirection:'asc'})
const {result:agentPage,items:agentItems,error:agentError,loading:agentLoading,pageSize:agentSize,go:goAgent,resize:resizeAgent,order:orderAgent,direction:agentDirection}=agentQuery
const {result:manualPage,items:manualItems,error:manualError,loading:manualLoading,pageSize:manualSize,go:goManual,resize:resizeManual,order:orderManual,direction:manualDirection}=manualQuery
const visibleAgents=computed(()=>resultRows('agent',agentItems.value))
const visibleManual=computed(()=>resultRows('manual',manualItems.value))
const optionKeys=['regions','workflows','statuses','metrics']
const agentOptions=ref(null),manualOptions=ref(null)
watch(agentPage,page=>{if(page)agentOptions.value=page.options},{immediate:true})
watch(manualPage,page=>{if(page)manualOptions.value=page.options},{immediate:true})
const options=computed(()=>Object.fromEntries(optionKeys.map(key=>[key,[...new Set([...(agentOptions.value?.[key]||[]),...(manualOptions.value?.[key]||[])])].sort()])))
const pool=computed(()=>agentPage.value?.pool)
const agentAvailable=computed(()=>pool.value?.status==='available')
function refresh(){return Promise.all([agentQuery.refresh(),manualQuery.refresh()])}
let filterTimer=null
watch(filters,()=>{
  clearTimeout(filterTimer)
  // Clear stale rows immediately when the query changes; debounce server reads.
  agentQuery.invalidate();manualQuery.invalidate()
  filterTimer=setTimeout(()=>{goAgent(1);goManual(1)},200)
})
watch(()=>store.refreshVersion,()=>{if(!agentLoading.value&&!manualLoading.value)refresh()})
onUnmounted(()=>{clearTimeout(filterTimer);rememberQuery('candidate-filters',{...filters});rememberQuery('candidate-selection',selected.value)})
function removeSelection(key){selected.value=selected.value.filter(value=>value!==key)}
function toggle(row){
  if(selected.value.includes(row.key)){selected.value=selected.value.filter(key=>key!==row.key);return}
  if(selected.value.length>=4){error.value='最多选择四条 Alpha 进行对比';return}
  error.value='';selected.value=[...selected.value,row.key]
}
function compareSelected(){
  if(!selected.value.length)return
  router.push({name:'compare',query:{
    agent:selected.value.filter(key=>key.startsWith('agent:')).map(key=>key.slice(6)),
    manual:selected.value.filter(key=>key.startsWith('manual:')).map(key=>key.slice(7))
  }})
}
function detail(row){
  return JSON.stringify({
    candidate_id:row.candidateId,policy_sha256:row.policy,evidence_sha256:row.evidence,
    expression:row.expression,fields:row.fields,operators:row.operators,idea:row.idea,metrics:row.metrics,
    data_reason:row.dataReason,operator_reason:row.operatorReason,economics:row.economics,
    settings:row.settings,units:row.units,failures:row.failures,pending:row.pending,
    local_self_correlation:row.localSelf,audit_stages:row.auditStages,preferred_evidence_available:row.preferredEvidenceAvailable,preferred_evidence:row.preferredEvidence,
    source_ref:row.sourceRef,candidate_ref:row.reference,receipt_ref:row.receipt
  },null,2)
}
function clearFilters(){Object.assign(filters,defaults)}
const agentColumns=[{"key":"c0","label":"Alpha ID","required":true,"class":"mono"},{"key":"c1","label":"Workflow / Region"},{"key":"c2","label":"Candidate"},{"key":"c3","label":"Preferred"},{"key":"c4","label":"RA fail count"},{"key":"c5","label":"本地 SC 预检"},{"key":"c6","label":"Sharpe / Fitness"},{"key":"c7","label":"Turnover / Drawdown"},{"key":"c8","label":"PC / SC"},{"key":"c9","label":"评估证据"},{"key":"c10","label":"对比","required":true}]
const manualColumns=[{"key":"c0","label":"名称 / Alpha ID","required":true},{"key":"c1","label":"Workflow / Region"},{"key":"c2","label":"手工记录中的审核字段"},{"key":"c3","label":"Sharpe / Fitness"},{"key":"c4","label":"Turnover / Drawdown"},{"key":"c5","label":"证据"},{"key":"c6","label":"对比","required":true}]
</script>
<template>
  <StatePanel title="候选筛选 · 仅浏览，不计算资格" :error="''" :loading="false" :empty="false">
    <p class="notice">筛选条件仅用于缩小研究浏览范围，不等于 RA、相关性、Candidate 或 Preferred 通过。Agent 指标必须绑定唯一非模拟评估证据；手工 Alpha 始终单独标记为非权威。</p>
    <p v-if="agentError" class="notice error" role="alert">Agent 成果不可读：{{ agentError }}</p>
    <p v-if="manualError" class="notice error" role="alert">手工记录不可读：{{ manualError }}</p>
    <p v-if="agentLoading" class="notice">正在读取 Agent Candidate 池…</p>
    <p v-else-if="!agentAvailable" class="notice warn-text">Agent Candidate 池不可读取或尚未发布；不会用手工记录代替。请刷新状态后重试。</p>
    <p v-else class="notice">Agent Candidate {{ pool.candidate_count ?? '未知' }} · Preferred {{ pool.preferred_count ?? '未知' }} · 当前索引记录 {{ pool.alpha_count ?? '未知' }}。</p>
    <div class="candidate-filters">
      <label>Alpha / Candidate ID<input v-model="filters.query" type="search" placeholder="搜索标识" /></label>
      <label>Region<select v-model="filters.region"><option value="">全部 Region</option><option v-for="value in options.regions" :key="value" :value="value">{{ value }}</option></select></label>
      <label>Workflow<select v-model="filters.workflow"><option value="">全部 Workflow</option><option v-for="value in options.workflows" :key="value" :value="value">{{ value }}</option></select></label>
      <label>Agent Candidate / 手工记录状态<select v-model="filters.status"><option value="">全部状态</option><option v-for="value in options.statuses" :key="value" :value="value">{{ value }}</option></select></label>
      <label>Sharpe ≥<input v-model="filters.minSharpe" type="number" step="any" /></label>
      <label>Fitness ≥<input v-model="filters.minFitness" type="number" step="any" /></label>
      <label>Turnover ≤<input v-model="filters.maxTurnover" type="number" step="any" /></label>
      <label>Drawdown ≤<input v-model="filters.maxDrawdown" type="number" step="any" /></label>
      <label>其他指标<select v-model="filters.metric"><option value="">不启用</option><option v-for="key in options.metrics" :key="key" :value="key">{{ key }}</option></select></label>
      <label>所选指标 ≥<input v-model="filters.minMetric" type="number" step="any" /></label>
      <label>所选指标 ≤<input v-model="filters.maxMetric" type="number" step="any" /></label>
      <div class="actions"><button type="button" @click="clearFilters">清空筛选</button><button type="button" @click="refresh">刷新结果</button><button type="button" class="primary" :disabled="!selected.length" @click="compareSelected">对比所选（{{ selected.length }}/4）</button></div>
    </div>
    <div v-if="selected.length" class="actions"><span>跨页已选：</span><button v-for="key in selected" :key="key" type="button" @click="removeSelection(key)">移除 {{ key }}</button></div>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p class="notice">启用数值条件时，缺失或未核验指标不会被当作 0，也不会匹配该条件。当前筛选：Agent {{ agentAvailable ? agentPage.total : '未知' }} 条 · 手工 {{ manualPage?.total ?? '未知' }} 条。</p>
  </StatePanel>

  <StatePanel title="Agent Candidate 池 · 平台索引只读" :error="''" :loading="false" :empty="false">
    <div class="actions"><label>Alpha ID 排序<select :value="agentDirection" @change="orderAgent($event.target.value)"><option value="asc">升序</option><option value="desc">降序</option></select></label></div>
    <p v-if="agentLoading" class="notice">读取当前页…</p>
    <p v-if="agentAvailable && !visibleAgents.length" class="notice">当前筛选没有匹配的 Agent Alpha。</p>
    <p v-if="!agentAvailable" class="notice">Candidate 池状态未知；本区不展示手工记录替代结果。</p>
    <DataTable v-if="agentAvailable && visibleAgents.length" :columns="agentColumns" :rows="visibleAgents" row-key="key" layout-key="candidate-agent" label="Agent Candidate 池">
      <template #cell-c0="{row}">{{ row.alphaId }}</template>
      <template #cell-c1="{row}">{{ row.workflow || '—' }} / {{ row.region || '—' }}</template>
      <template #cell-c2="{row}">{{ row.status || '未知' }}</template>
      <template #cell-c3="{row}">{{ row.preferred || '未知' }}</template>
      <template #cell-c4="{row}">{{ getValue(row,'ra') }}</template>
      <template #cell-c5="{row}">{{ row.localSelfStatus }} / {{ getValue(row,'localSelf.value') }}</template>
      <template #cell-c6="{row}">{{ getValue(row,'metrics.sharpe') }} / {{ getValue(row,'metrics.fitness') }}</template>
      <template #cell-c7="{row}">{{ getValue(row,'metrics.turnover') }} / {{ getValue(row,'metrics.drawdown') }}</template>
      <template #cell-c8="{row}">{{ getValue(row,'metrics.prod') }} / {{ getValue(row,'metrics.self') }}</template>
      <template #cell-c9="{row}">{{ row.evidenceAvailable ? '唯一 SHA 匹配' : '评估明细待核验' }}</template>
      <template #cell-c10="{row}"><input type="checkbox" :checked="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.alphaId+' 对比'" @change="toggle(row)" /></template>
      <template #detail="{row}"><details><summary>{{ row.alphaId }} · 研究与证据详情</summary><pre class="detail">{{ detail(row) }}</pre></details></template>
    </DataTable>
    <PaginationControls :result="agentAvailable?agentPage:null" :page-size="agentSize" :busy="agentLoading" @page="goAgent" @size="resizeAgent" />
  </StatePanel>

  <StatePanel title="手工 Alpha 记录 · 非权威" :error="''" :loading="false" :empty="false">
    <p class="notice">手工记录仅用于整理研究材料和人工回填，不是 Agent Candidate 池，也不能证明平台审核通过。</p>
    <div class="actions"><label>记录 ID 排序<select :value="manualDirection" @change="orderManual($event.target.value)"><option value="asc">升序</option><option value="desc">降序</option></select></label></div>
    <p v-if="manualLoading" class="notice">读取当前页…</p>
    <p v-else-if="!manualPage" class="notice">手工项目记录不可读取。</p>
    <p v-else-if="!visibleManual.length" class="notice">当前筛选没有匹配的手工 Alpha。</p>
    <DataTable v-if="manualPage && visibleManual.length" :columns="manualColumns" :rows="visibleManual" row-key="key" layout-key="candidate-manual" label="手工 Alpha 成果">
      <template #cell-c0="{row}">{{ row.name }}<div class="mono muted">{{ row.alphaId || '未绑定' }}</div></template>
      <template #cell-c1="{row}">{{ row.workflow || '—' }} / {{ row.region || '—' }}</template>
      <template #cell-c2="{row}">{{ row.status }} / {{ row.preferred || '—' }}</template>
      <template #cell-c3="{row}">{{ getValue(row,'metrics.sharpe') }} / {{ getValue(row,'metrics.fitness') }}</template>
      <template #cell-c4="{row}">{{ getValue(row,'metrics.turnover') }} / {{ getValue(row,'metrics.drawdown') }}</template>
      <template #cell-c5="{row}">手工 · 非权威</template>
      <template #cell-c6="{row}"><input type="checkbox" :checked="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.name+' 对比'" @change="toggle(row)" /></template>
      <template #detail="{row}"><details><summary>{{ row.name }} · 研究材料详情</summary><pre class="detail">{{ detail(row) }}</pre></details></template>
    </DataTable>
    <PaginationControls :result="manualPage" :page-size="manualSize" :busy="manualLoading" @page="goManual" @size="resizeManual" />
  </StatePanel>
</template>
