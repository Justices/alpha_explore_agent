<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { agentAlphaRows, manualAlphaRows, getValue } from '../compare/compare.js'
import { candidateFilterOptions, filterCandidateRows } from './candidates.js'
import './candidates.css'

const store=useWorkbenchStore(),router=useRouter()
const filters=reactive({query:'',region:'',workflow:'',status:'',minSharpe:'',minFitness:'',maxTurnover:'',maxDrawdown:'',metric:'',minMetric:'',maxMetric:''})
const selected=ref([]),error=ref('')
const agents=computed(()=>agentAlphaRows(store.agent).map(row=>({...row,key:'agent:'+row.id})))
const manual=computed(()=>manualAlphaRows(store.records).map(row=>({...row,key:'manual:'+row.id})))
const all=computed(()=>[...agents.value,...manual.value])
const options=computed(()=>candidateFilterOptions(all.value))
const visibleAgents=computed(()=>filterCandidateRows(agents.value,filters))
const visibleManual=computed(()=>filterCandidateRows(manual.value,filters))
const selectedRows=computed(()=>selected.value.map(key=>all.value.find(row=>row.key===key)).filter(Boolean))
const pool=computed(()=>store.agent?.global_alpha_pool)
const agentAvailable=computed(()=>pool.value?.status==='available')
watch(all,rows=>{selected.value=selected.value.filter(key=>rows.some(row=>row.key===key))})
function toggle(row){
  if(selected.value.includes(row.key)){selected.value=selected.value.filter(key=>key!==row.key);return}
  if(selected.value.length>=4){error.value='最多选择四条 Alpha 进行对比';return}
  error.value='';selected.value=[...selected.value,row.key]
}
function compareSelected(){
  if(!selectedRows.value.length)return
  router.push({name:'compare',query:{
    agent:selectedRows.value.filter(row=>row.source==='Agent').map(row=>row.id),
    manual:selectedRows.value.filter(row=>row.source!=='Agent').map(row=>row.id)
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
function clearFilters(){Object.assign(filters,{query:'',region:'',workflow:'',status:'',minSharpe:'',minFitness:'',maxTurnover:'',maxDrawdown:'',metric:'',minMetric:'',maxMetric:''})}
</script>
<template>
  <StatePanel title="候选筛选 · 仅浏览，不计算资格" :error="''" :loading="false" :empty="false">
    <p class="notice">筛选条件仅用于缩小研究浏览范围，不等于 RA、相关性、Candidate 或 Preferred 通过。Agent 指标必须绑定唯一非模拟评估证据；手工 Alpha 始终单独标记为非权威。</p>
    <p v-if="store.errors.agent" class="notice error">Agent 状态不可读：{{ store.errors.agent }}</p>
    <p v-if="store.errors.recordsResult" class="notice error">手工记录不可读：{{ store.errors.recordsResult }}</p>
    <p v-if="!store.agent && store.loading" class="notice">正在读取 Agent Candidate 池…</p>
    <p v-else-if="!agentAvailable" class="notice warn-text">Agent Candidate 池不可读取或尚未发布；不会用手工记录代替。请刷新状态后重试。</p>
    <p v-else class="notice">Agent Candidate {{ pool.candidate_count ?? '未知' }} · Preferred {{ pool.preferred_count ?? '未知' }} · 当前索引记录 {{ agents.length }}。</p>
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
      <div class="actions"><button type="button" @click="clearFilters">清空筛选</button><button type="button" class="primary" :disabled="!selectedRows.length" @click="compareSelected">对比所选（{{ selectedRows.length }}/4）</button></div>
    </div>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p class="notice">启用数值条件时，缺失或未核验指标不会被当作 0，也不会匹配该条件。当前筛选：Agent {{ visibleAgents.length }} 条 · 手工 {{ visibleManual.length }} 条。</p>
  </StatePanel>

  <StatePanel title="Agent Candidate 池 · 平台索引只读" :error="''" :loading="store.loading && !store.agent" :empty="false">
    <p v-if="agentAvailable && !visibleAgents.length" class="notice">当前筛选没有匹配的 Agent Alpha。</p>
    <p v-if="!agentAvailable" class="notice">Candidate 池状态未知；本区不展示手工记录替代结果。</p>
    <div v-if="agentAvailable && visibleAgents.length" class="scroll"><table>
      <thead><tr><th>Alpha ID</th><th>Workflow / Region</th><th>Candidate</th><th>Preferred</th><th>RA fail count</th><th>本地 SC 预检</th><th>Sharpe / Fitness</th><th>Turnover / Drawdown</th><th>PC / SC</th><th>评估证据</th><th>对比</th></tr></thead>
      <tbody><tr v-for="row in visibleAgents" :key="row.key">
        <td class="mono">{{ row.alphaId }}</td><td>{{ row.workflow || '—' }} / {{ row.region || '—' }}</td>
        <td>{{ row.status || '未知' }}</td><td>{{ row.preferred || '未知' }}</td><td>{{ getValue(row,'ra') }}</td>
        <td>{{ row.localSelfStatus }} / {{ getValue(row,'localSelf.value') }}</td>
        <td>{{ getValue(row,'metrics.sharpe') }} / {{ getValue(row,'metrics.fitness') }}</td>
        <td>{{ getValue(row,'metrics.turnover') }} / {{ getValue(row,'metrics.drawdown') }}</td>
        <td>{{ getValue(row,'metrics.prod') }} / {{ getValue(row,'metrics.self') }}</td>
        <td>{{ row.evidenceAvailable ? '唯一 SHA 匹配' : '评估明细待核验' }}</td>
        <td><input type="checkbox" :checked="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.alphaId+' 对比'" @change="toggle(row)" /></td>
      </tr><tr v-for="row in visibleAgents" :key="row.key+':details'"><td colspan="11"><details><summary>{{ row.alphaId }} · 研究与证据详情</summary><pre class="detail">{{ detail(row) }}</pre></details></td></tr></tbody>
    </table></div>
  </StatePanel>

  <StatePanel title="手工 Alpha 记录 · 非权威" :error="''" :loading="store.loading && !store.recordsResult" :empty="false">
    <p class="notice">手工记录仅用于整理研究材料和人工回填，不是 Agent Candidate 池，也不能证明平台审核通过。</p>
    <p v-if="!store.records" class="notice">手工项目记录不可读取。</p>
    <p v-else-if="!visibleManual.length" class="notice">当前筛选没有匹配的手工 Alpha。</p>
    <div v-if="store.records && visibleManual.length" class="scroll"><table>
      <thead><tr><th>名称 / Alpha ID</th><th>Workflow / Region</th><th>手工记录中的审核字段</th><th>Sharpe / Fitness</th><th>Turnover / Drawdown</th><th>证据</th><th>对比</th></tr></thead>
      <tbody><tr v-for="row in visibleManual" :key="row.key">
        <td>{{ row.name }}<div class="mono muted">{{ row.alphaId || '未绑定' }}</div></td><td>{{ row.workflow || '—' }} / {{ row.region || '—' }}</td>
        <td>{{ row.status }} / {{ row.preferred || '—' }}</td>
        <td>{{ getValue(row,'metrics.sharpe') }} / {{ getValue(row,'metrics.fitness') }}</td>
        <td>{{ getValue(row,'metrics.turnover') }} / {{ getValue(row,'metrics.drawdown') }}</td>
        <td>手工 · 非权威</td>
        <td><input type="checkbox" :checked="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.name+' 对比'" @change="toggle(row)" /></td>
      </tr><tr v-for="row in visibleManual" :key="row.key+':details'"><td colspan="7"><details><summary>{{ row.name }} · 研究材料详情</summary><pre class="detail">{{ detail(row) }}</pre></details></td></tr></tbody>
    </table></div>
  </StatePanel>
</template>
