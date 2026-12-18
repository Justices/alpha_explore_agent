<script setup>
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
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
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
import './candidates.css'

const props=defineProps({qualification:{type:String,default:"candidate"}})
const store=useWorkbenchStore(),router=useRouter()
const viewTitle=computed(()=>props.qualification==="preferred"?"优选 Alpha":"候选 Alpha")
const defaults={query:'',region:'',workflow:'',status:'',minSharpe:'',minFitness:'',maxTurnover:'',maxDrawdown:'',metric:'',minMetric:'',maxMetric:''}
const filters=reactive(recallQuery('qualification-filters:'+props.qualification,{...defaults}))
const selected=ref(recallQuery('candidate-selection',[])),error=ref('')
const agentQuery=usePagedQuery(args=>readAlphaPage('agent',{...args,filters:{...filters,qualification:props.qualification}}),{key:'qualification:'+props.qualification,initialDirection:'asc'})
const {result:agentPage,items:agentItems,error:agentError,loading:agentLoading,pageSize:agentSize,go:goAgent,resize:resizeAgent,order:orderAgent,direction:agentDirection}=agentQuery
const visibleAgents=computed(()=>resultRows('agent',agentItems.value))
const optionKeys=['regions','workflows','statuses','metrics']
const agentOptions=ref(null)
watch(agentPage,page=>{if(page)agentOptions.value=page.options},{immediate:true})
const options=computed(()=>Object.fromEntries(optionKeys.map(key=>[key,[...new Set(agentOptions.value?.[key]||[])].sort()])))
const pool=computed(()=>agentPage.value?.pool)
const agentAvailable=computed(()=>pool.value?.status==='available')
function refresh(){return agentQuery.refresh()}
let filterTimer=null
watch(filters,()=>{
  clearTimeout(filterTimer)
  // Clear stale rows immediately when the query changes; debounce server reads.
  agentQuery.invalidate()
  filterTimer=setTimeout(()=>{goAgent(1)},200)
})
watch(()=>store.refreshVersion,()=>{if(!agentLoading.value)refresh()})
onUnmounted(()=>{clearTimeout(filterTimer);rememberQuery('qualification-filters:'+props.qualification,{...filters});rememberQuery('candidate-selection',selected.value)})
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
const metricFilters=computed(()=>['minSharpe','minFitness','maxTurnover','maxDrawdown','metric','minMetric','maxMetric']
  .filter(key=>filters[key]!==''&&filters[key]!=null).length)
const agentColumns=[{"key":"c0","label":"Alpha ID","required":true,"class":"mono"},{"key":"c1","label":"Workflow / Region"},{"key":"c2","label":"Candidate"},{"key":"c3","label":"Preferred"},{"key":"c4","hiddenByDefault":true,"label":"RA fail count"},{"key":"c5","label":"本地 SC 预检"},{"key":"c6","label":"Sharpe / Fitness"},{"key":"c7","hiddenByDefault":true,"label":"Turnover / Drawdown"},{"key":"c8","hiddenByDefault":true,"label":"PC / SC"},{"key":"c9","label":"评估证据","required":true},{"key":"c10","label":"对比","required":true}]
</script>
<template>
  <StatePanel :title="viewTitle+' 列表'">
    <template #actions>
      <RouterLink v-if="!selected.length" to="/compare">指标对比</RouterLink>
      <button v-else type="button" class="primary" @click="compareSelected">对比所选（{{selected.length}}/4）</button>
    </template>
    <p v-if="agentError" class="notice error" role="alert">读取失败。{{agentError}}</p>
    <p v-else-if="agentLoading" role="status">正在读取结果…</p>
    <p v-else-if="!agentAvailable" class="warn-text">资格记录不可用或尚未发布，请刷新重试。</p>
    <p v-else>仅显示已获相应资格的 Alpha。筛选不会改变资格。失败与待补项可在审核历史中查看。</p>
    <div class="candidate-filters">
      <label>Alpha / Candidate ID<input v-model="filters.query" type="search" placeholder="搜索标识" /></label>
      <label>Region<select v-model="filters.region"><option value="">全部 Region</option><option v-for="value in options.regions" :key="value" :value="value">{{ value }}</option></select></label>
      <label>Workflow<select v-model="filters.workflow"><option value="">全部 Workflow</option><option v-for="value in options.workflows" :key="value" :value="value">{{ value }}</option></select></label>
      <label>Alpha ID 排序<select :value="agentDirection" @change="orderAgent($event.target.value)"><option value="asc">升序</option><option value="desc">降序</option></select></label>
    </div>
    <details>
      <summary>更多指标筛选{{metricFilters?'（已设置 '+metricFilters+' 项）':''}}</summary>
      <p>缺失或未核验的指标不匹配数值条件。</p>
      <div class="candidate-filters">
      <label>Sharpe ≥<input v-model="filters.minSharpe" type="number" step="any" /></label>
      <label>Fitness ≥<input v-model="filters.minFitness" type="number" step="any" /></label>
      <label>Turnover ≤<input v-model="filters.maxTurnover" type="number" step="any" /></label>
      <label>Drawdown ≤<input v-model="filters.maxDrawdown" type="number" step="any" /></label>
      <label>其他指标<select v-model="filters.metric"><option value="">不启用</option><option v-for="key in options.metrics" :key="key" :value="key">{{ key }}</option></select></label>
      <label>所选指标 ≥<input v-model="filters.minMetric" type="number" step="any" /></label>
      <label>所选指标 ≤<input v-model="filters.maxMetric" type="number" step="any" /></label>
      </div>
    </details>
    <div class="actions">
      <button type="button" @click="clearFilters">清空筛选</button>
      <button type="button" @click="refresh">刷新结果</button>
      <button v-for="key in selected" :key="key" type="button" @click="removeSelection(key)">移除 {{key.slice(key.indexOf(':')+1)}}</button>
    </div>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="agentAvailable && !visibleAgents.length">没有匹配的{{viewTitle}}。</p>
    <BulkSelection :keys="visibleAgents.map(row=>row.key)" :selected="selected" :limit="4" :busy="agentLoading||!agentAvailable" @select-page="selected=mergeSelection(selected,visibleAgents.map(row=>row.key),4)||selected" @deselect-page="selected=removeSelectionKeys(selected,visibleAgents.map(row=>row.key))" @clear="selected=[]"/>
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
      <template #cell-c9="{row}">{{ row.evidenceAvailable ? '已匹配' : '评估明细待核验' }}</template>
      <template #cell-c10="{row}"><input type="checkbox" :checked="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.alphaId+' 对比'" @change="toggle(row)" /></template>
      <template #detail="{row}"><OnDemandDetails :label="row.alphaId+' · 研究与证据详情'">
        <p v-if="row.expression">表达式 {{row.expression}}</p>
        <p v-if="row.idea">研究思路 {{row.idea}}</p>
        <p>RA 失败项 {{getValue(row,'ra')}} · PC {{getValue(row,'metrics.prod')}} · SC {{getValue(row,'metrics.self')}}</p>
        <p v-if="row.failures?.length" class="error">失败 {{getValue(row,'failures')}}</p>
        <p v-if="row.pending?.length" class="warn-text">待补 {{getValue(row,'pending')}}</p>
        <OnDemandDetails label="核对原始证据"><pre class="detail">{{detail(row)}}</pre></OnDemandDetails>
      </OnDemandDetails></template>
    </DataTable>
    <PaginationControls :result="agentAvailable?agentPage:null" :page-size="agentSize" :busy="agentLoading" @page="goAgent" @size="resizeAgent" />
  </StatePanel>

</template>
