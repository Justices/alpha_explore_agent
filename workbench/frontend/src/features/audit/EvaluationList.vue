<script setup>
import { ElAlert, ElButton, ElOption, ElTag } from 'element-plus'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {workflowLabel} from '../../shared/ui/research-labels.js'
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { readEvaluations, sortOptions, evidenceOrigin } from '../../shared/api/evaluations.js'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {recallQuery,rememberQuery} from '../../shared/state/query-memory.js'
const props=defineProps({kind:{type:String,required:true,validator:x=>['candidate','preferred'].includes(x)}})
const store=useWorkbenchStore()
const rows=ref(null),error=ref(''),busy=ref(false)
const saved=recallQuery('evaluation:'+props.kind,{page:1,pageSize:20,sort:'updated_at',direction:'desc'})
const page=ref(saved.page),pageSize=ref(saved.pageSize),sort=ref(saved.sort),direction=ref(saved.direction)
let request=0,controller=null,initialLoadSettled=false
const options=computed(()=>sortOptions[props.kind])
const result=computed(()=>rows.value?.rows||[])
const isCandidate=computed(()=>props.kind==='candidate')
const title=computed(()=>isCandidate.value?'Candidate 审核历史 · 只读':'Preferred 复核历史 · 只读')
function time(x){const v=x?.updated_at||x?.created_at;return !v?'—':Number.isNaN(Date.parse(v))?v:new Date(v).toLocaleString('zh-CN')}
function text(x){return x==null||x===''?'—':typeof x==='object'?JSON.stringify(x):String(x)}
function pairwiseText(values){
  if(!values || typeof values!=='object')return text(values)
  return Object.entries(values).map(([id,value])=>id+' '+text(value)).join('、') || '—'
}
function refs(row){
  return JSON.stringify({
    review_id:row.id,current_review_id:row.current_review_id,current_reviewed_at:row.current_reviewed_at,
    policy_sha256:row.policy_sha256,evidence_sha256:row.evidence_sha256,
    source_ref:row.source_ref,candidate_ref:row.candidate_ref,preferred_ref:row.preferred_ref,
    metrics:row.metrics,correlations:row.correlations,gate_evidence:row.gate_evidence,
    evidence_refs:row.evidence_refs,thresholds:row.thresholds,
    failures:row.failures,pending:row.pending
  },null,2)
}
async function load(){
  const seq=++request
  controller?.abort();controller=new AbortController()
  const pageVersion=page.value>1 && rows.value?.page!==page.value ? rows.value?.page_version : undefined
  busy.value=true;error.value='';rows.value=null
  try {
    const next=await readEvaluations({pageVersion,kind:props.kind,page:page.value,pageSize:pageSize.value,sort:sort.value,direction:direction.value,signal:controller.signal})
    if(seq===request) rows.value=next
  } catch(e){if(seq===request && e.name!=='AbortError') error.value=e.message}
  finally{if(seq===request){busy.value=false;initialLoadSettled=true}}
}
watch([page,pageSize,sort,direction],load)
watch(()=>store.refreshVersion,()=>{if(initialLoadSettled)load()})
onMounted(load)
onUnmounted(()=>{rememberQuery('evaluation:'+props.kind,{page:page.value,pageSize:pageSize.value,sort:sort.value,direction:direction.value});request++;controller?.abort()})
function changeSize(size){pageSize.value=size;page.value=1}
function changeSort(){page.value=1}
function flip(){direction.value=direction.value==='desc'?'asc':'desc';page.value=1}
function go(n){page.value=Math.max(1,Math.min(rows.value?.total_pages||1,n))}
const evaluationColumns=[{"key":"c0","label":"Alpha","required":true,"class":"mono"},{"key":"c1","label":"更新时间"},{"key":"c2","hiddenByDefault":true,"label":"流程"},{"key":"c3","label":"证据来源"},{"key":"c4","label":"审核状态"},{"key":"c5","hiddenByDefault":true,"label":"RA fail count"},{"key":"c6","label":"Sharpe / Fitness / Turnover"},{"key":"c7","hiddenByDefault":true,"label":"Drawdown / Coverage / Robustness / Costs"},{"key":"c8","hiddenByDefault":true,"label":"PC / SC / Pairwise"},{"key":"c9","hiddenByDefault":true,"label":"本地自相关预检"},{"key":"c10","label":"资格 / 版本"},{"key":"c11","label":"失败 / 待补","class":"wrap","required":true},{"key":"c12","label":"明细","required":true}]
</script>
<template>
  <StatePanel :title="title" :error="''" :loading="false" :empty="false">
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="busy" class="notice">正在读取审核历史…</p>
    <p v-else-if="rows && !result.length" class="notice">当前筛选下没有审核历史；可以修改排序或刷新。</p>
    <div class="form-row audit-controls">
      <SelectField label="排序" v-model="sort" @change="changeSort">
        <ElOption v-for="(label,key) in options" :key="key" :value="key" :label="label" />
      </SelectField>
      <ElButton @click="flip">{{ direction==='desc'?'降序 ↓':'升序 ↑' }}</ElButton>
      <ElButton :disabled="busy" @click="load">刷新</ElButton>
      <span class="muted">缺失指标不推断、不补零</span>
    </div>
    <DataTable stack-on-mobile v-if="rows && result.length" :columns="evaluationColumns" :rows="result" :row-key="(row,index)=>(row.task_id||'')+':'+(row.path||row.id||row.alpha_id||index)" :layout-key="'evaluation-'+props.kind" label="审核历史">
      <template #cell-c0="{row,index}">{{ text(row.alpha_id) }}</template>
      <template #cell-c1="{row,index}">{{ time(row) }}</template>
      <template #cell-c2="{row,index}">{{ workflowLabel(row) }}</template>
      <template #cell-c3="{row,index}">{{ evidenceOrigin(row) }}</template>
      <template #cell-c4="{row,index}">
        <div>原结论 <ElTag round type="info">{{ text(isCandidate ? row.candidate_status || row.status : row.preferred_status || row.status) }}</ElTag></div>
        <div>当前资格 {{ text(isCandidate ? row.current_candidate_status : row.current_preferred_status) }}</div>
      </template>
      <template #cell-c5="{row,index}">{{ text(row.ra_fail_count) }}</template>
      <template #cell-c6="{row,index}">{{ text(row.metrics?.sharpe) }} / {{ text(row.metrics?.fitness) }} / {{ text(row.metrics?.turnover) }}</template>
      <template #cell-c7="{row,index}">{{ text(row.metrics?.drawdown) }} / {{ text(row.metrics?.coverage) }} / {{ text(row.metrics?.robustness) }} / {{ text(row.metrics?.costs) }}</template>
      <template #cell-c8="{row,index}">{{ text(row.correlations?.prod) }} / {{ text(row.correlations?.self) }} / {{pairwiseText(row.correlations?.pairwise)}}</template>
      <template #cell-c9="{row,index}">{{ text(row.evidence_refs?.local_self_correlation?.status) }} / {{ text(row.evidence_refs?.local_self_correlation?.value) }} / {{ text(row.evidence_refs?.local_self_correlation?.limit) }}</template>
      <template #cell-c10="{row,index}">{{ row.policy_current===false?'策略已过期':row.policy_current===true?'策略一致':'版本待核验' }}
            · {{ row.evidence_origin==='OFFLINE_DOMAIN_MOCK'?'模拟':row.qualified===true?'服务端符合':row.qualified===false?'不符合':'未判定' }}</template>
      <template #cell-c11="{row,index}">失败：{{ (row.failures||[]).join('、')||'—' }}；待补：{{ (row.pending||[]).join('、')||'—' }}</template>
      <template #cell-c12="{row,index}"><OnDemandDetails label="审核 / 证据明细"><pre class="detail">{{ refs(row) }}</pre></OnDemandDetails></template>
    </DataTable>
    <PaginationControls :result="rows" :page-size="pageSize" :busy="busy" :sizes="[10,20,50,100]" @page="go" @size="changeSize" />
  </StatePanel>

</template>
