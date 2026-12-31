<script setup>
import { ElAlert, ElButton, ElCheckbox, ElInput, ElOption, ElTag } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import CopyText from '../../shared/ui/CopyText.vue'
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
import StickyActionBar from '../../shared/ui/StickyActionBar.vue'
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
    task_id:row.taskId,alpha_id:row.alphaId,candidate_id:row.candidateId,
    review_id:row.reviewId,audit_id:row.auditRef,policy_sha256:row.policy,evidence_sha256:row.evidence,
    metrics:row.metrics,audit_stages:row.auditStages,source_ref:row.sourceRef,candidate_ref:row.reference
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
      <ElButton v-else type="primary" @click="compareSelected">对比所选（{{selected.length}}/4）</ElButton>
    </template>
    <ElAlert v-if="agentError" type="error" :closable="false" show-icon :title="'读取失败。' + agentError" />
    <p v-else-if="agentLoading" role="status">正在读取结果…</p>
    <p v-else-if="!agentAvailable" class="warn-text">资格记录不可用或尚未发布，请刷新重试。</p>
    <p v-else>仅显示已获相应资格的 Alpha。筛选不会改变资格。失败与待补项可在审核历史中查看。</p>
    <div class="candidate-filters">
      <label>Alpha / Candidate ID<ElInput v-model="filters.query" type="search" clearable placeholder="搜索标识" /></label>
      <SelectField label="Region" v-model="filters.region" empty-label="全部 Region" filterable>
        <ElOption v-for="value in options.regions" :key="value" :value="value" :label="value" />
      </SelectField>
      <SelectField label="Workflow" v-model="filters.workflow" empty-label="全部 Workflow">
        <ElOption v-for="value in options.workflows" :key="value" :value="value" :label="value" />
      </SelectField>
      <SelectField label="Alpha ID 排序" :model-value="agentDirection" @change="orderAgent($event)">
        <ElOption value="asc" label="升序" />
        <ElOption value="desc" label="降序" />
      </SelectField>
    </div>
    <OnDemandDetails :label="'更多指标筛选' + (metricFilters?'（已设置 '+metricFilters+' 项）':'')">
      <p>缺失或未核验的指标不匹配数值条件。</p>
      <div class="candidate-filters">
      <label>Sharpe ≥<ElInput v-model.number="filters.minSharpe" type="number" step="any" /></label>
      <label>Fitness ≥<ElInput v-model.number="filters.minFitness" type="number" step="any" /></label>
      <label>Turnover ≤<ElInput v-model.number="filters.maxTurnover" type="number" step="any" /></label>
      <label>Drawdown ≤<ElInput v-model.number="filters.maxDrawdown" type="number" step="any" /></label>
      <SelectField label="其他指标" v-model="filters.metric" empty-label="不启用" filterable>
        <ElOption v-for="key in options.metrics" :key="key" :value="key" :label="key" />
      </SelectField>
      <label>所选指标 ≥<ElInput v-model.number="filters.minMetric" type="number" step="any" /></label>
      <label>所选指标 ≤<ElInput v-model.number="filters.maxMetric" type="number" step="any" /></label>
      </div>
    </OnDemandDetails>
    <div class="actions">
      <ElButton @click="clearFilters">清空筛选</ElButton>
      <ElButton @click="refresh">刷新结果</ElButton>
      <ElButton v-for="key in selected" :key="key" @click="removeSelection(key)">移除 {{key.slice(key.indexOf(':')+1)}}</ElButton>
    </div>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="agentAvailable && !visibleAgents.length">没有匹配的{{viewTitle}}。</p>
    <BulkSelection :keys="visibleAgents.map(row=>row.key)" :selected="selected" :limit="4" :busy="agentLoading||!agentAvailable" @select-page="selected=mergeSelection(selected,visibleAgents.map(row=>row.key),4)||selected" @deselect-page="selected=removeSelectionKeys(selected,visibleAgents.map(row=>row.key))" @clear="selected=[]"/>
    <DataTable stack-on-mobile v-if="agentAvailable && visibleAgents.length" :columns="agentColumns" :rows="visibleAgents" row-key="key" layout-key="candidate-agent" label="Agent Candidate 池">
      <template #cell-c0="{row}"><CopyText :value="row.alphaId" label="复制 Alpha ID" /></template>
      <template #cell-c1="{row}">{{ row.workflow || '—' }} / {{ row.region || '—' }}</template>
      <template #cell-c2="{row}"><ElTag round type="info">{{ row.status || '未知' }}</ElTag></template>
      <template #cell-c3="{row}"><ElTag round type="info">{{ row.preferred || '未知' }}</ElTag></template>
      <template #cell-c4="{row}">{{ getValue(row,'ra') }}</template>
      <template #cell-c5="{row}">{{ getValue(row,'metrics.local') }}</template>
      <template #cell-c6="{row}">{{ getValue(row,'metrics.sharpe') }} / {{ getValue(row,'metrics.fitness') }}</template>
      <template #cell-c7="{row}">{{ getValue(row,'metrics.turnover') }} / {{ getValue(row,'metrics.drawdown') }}</template>
      <template #cell-c8="{row}">{{ getValue(row,'metrics.prod') }} / {{ getValue(row,'metrics.self') }}</template>
      <template #cell-c9="{row}">{{ row.evidenceAvailable ? '已匹配' : '评估明细待核验' }}</template>
      <template #cell-c10="{row}"><ElCheckbox :model-value="selected.includes(row.key)" :disabled="selected.length>=4&&!selected.includes(row.key)" :aria-label="'选择 '+row.alphaId+' 对比'" @change="toggle(row)" /></template>
      <template #detail="{row}"><OnDemandDetails :label="row.alphaId+' · 研究与证据详情'">
        <p>RA 失败项 {{getValue(row,'ra')}} · PC {{getValue(row,'metrics.prod')}} · SC {{getValue(row,'metrics.self')}}</p>
        <ElAlert v-if="row.failures?.length" type="error" :closable="false" show-icon :title="'失败 ' + getValue(row,'failures')" />
        <p v-if="row.pending?.length" class="warn-text">待补 {{getValue(row,'pending')}}</p>
        <p v-if="row.auditStages?.preferred.failures?.length">优选未通过项 {{getValue(row,'auditStages.preferred.failures')}}</p>
        <p v-if="row.auditStages?.preferred.pending?.length" class="warn-text">优选待补 {{getValue(row,'auditStages.preferred.pending')}}</p>
        <OnDemandDetails label="核对原始证据"><pre class="detail">{{detail(row)}}</pre></OnDemandDetails>
      </OnDemandDetails></template>
    </DataTable>
    <PaginationControls :result="agentAvailable?agentPage:null" :page-size="agentSize" :busy="agentLoading" @page="goAgent" @size="resizeAgent" />
    <StickyActionBar v-if="selected.length" label="候选对比操作栏">
      <template #summary>
        <span>已选择 <strong>{{selected.length}}/4</strong> 条 Alpha</span>
        <ElTag v-for="key in selected" :key="key" closable size="small" round @close="removeSelection(key)">
          {{key.slice(key.indexOf(':')+1)}}
        </ElTag>
      </template>
      <ElButton @click="selected=[]">清空</ElButton>
      <ElButton type="primary" @click="compareSelected">进入对比</ElButton>
    </StickyActionBar>
  </StatePanel>

</template>
