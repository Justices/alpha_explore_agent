<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { readEvaluations, sortOptions, evidenceOrigin } from '../../shared/api/evaluations.js'
const props=defineProps({kind:{type:String,required:true,validator:x=>['candidate','preferred'].includes(x)}})
const rows=ref(null),error=ref(''),busy=ref(false)
const page=ref(1),pageSize=ref(20),sort=ref('updated_at'),direction=ref('desc')
let request=0,controller=null
const options=computed(()=>sortOptions[props.kind])
const result=computed(()=>rows.value?.rows||[])
const isCandidate=computed(()=>props.kind==='candidate')
const title=computed(()=>isCandidate.value?'Candidate 审核历史 · 只读':'Preferred 复核历史 · 只读')
function time(x){const v=x?.updated_at||x?.created_at;return !v?'—':Number.isNaN(Date.parse(v))?v:new Date(v).toLocaleString('zh-CN')}
function text(x){return x==null||x===''?'—':typeof x==='object'?JSON.stringify(x):String(x)}
function refs(row){
  return JSON.stringify({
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
  busy.value=true;error.value='';rows.value=null
  try {
    const next=await readEvaluations({kind:props.kind,page:page.value,pageSize:pageSize.value,sort:sort.value,direction:direction.value,signal:controller.signal})
    if(seq===request) rows.value=next
  } catch(e){if(seq===request && e.name!=='AbortError') error.value=e.message}
  finally{if(seq===request)busy.value=false}
}
watch([page,pageSize,sort,direction],load)
onMounted(load)
onUnmounted(()=>{request++;controller?.abort()})
function changeSize(){page.value=1}
function changeSort(){page.value=1}
function flip(){direction.value=direction.value==='desc'?'asc':'desc';page.value=1}
function go(n){page.value=Math.max(1,Math.min(rows.value?.total_pages||1,n))}
</script>
<template>
  <StatePanel :title="title" :error="''" :loading="false" :empty="false">
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="busy" class="notice">正在读取审核历史…</p>
    <p v-else-if="rows && !result.length" class="notice">当前筛选下没有审核历史；可以修改排序或刷新。</p>
    <div class="audit-controls">
      <label>排序
        <select v-model="sort" @change="changeSort">
          <option v-for="(label,key) in options" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
      <button type="button" @click="flip">{{ direction==='desc'?'降序 ↓':'升序 ↑' }}</button>
      <label>每页
        <select v-model.number="pageSize" @change="changeSize">
          <option :value="10">10</option><option :value="20">20</option><option :value="50">50</option><option :value="100">100</option>
        </select>
      </label>
      <button type="button" :disabled="busy" @click="load">刷新</button>
      <span class="muted">缺失指标不推断、不补零</span>
    </div>
    <div v-if="rows && result.length" class="scroll">
      <table>
        <thead><tr><th>Alpha</th><th>更新时间</th><th>流程</th><th>证据来源</th><th>审核状态</th><th>RA fail count</th><th>Sharpe / Fitness / Turnover</th><th>Drawdown / Coverage / Robustness / Costs</th><th>PC / SC / Pairwise</th><th>本地自相关预检</th><th>资格 / 版本</th><th>失败 / 待补</th><th>审核与证据明细</th></tr></thead>
        <tbody><tr v-for="(row,index) in result" :key="row.id || row.alpha_id + ':' + index">
          <td class="mono">{{ text(row.alpha_id) }}</td><td>{{ time(row) }}</td><td>{{ text(row.workflow) }}</td>
          <td>{{ evidenceOrigin(row) }}</td><td>{{ text(isCandidate ? row.candidate_status || row.status : row.preferred_status || row.status) }}</td>
          <td>{{ text(row.ra_fail_count) }}</td>
          <td>{{ text(row.metrics?.sharpe) }} / {{ text(row.metrics?.fitness) }} / {{ text(row.metrics?.turnover) }}</td>
          <td>{{ text(row.metrics?.drawdown) }} / {{ text(row.metrics?.coverage) }} / {{ text(row.metrics?.robustness) }} / {{ text(row.metrics?.costs) }}</td>
          <td>{{ text(row.correlations?.prod) }} / {{ text(row.correlations?.self) }} / {{ text(row.correlations?.pairwise) }}</td>
          <td>{{ text(row.evidence_refs?.local_self_correlation?.status) }} / {{ text(row.evidence_refs?.local_self_correlation?.value) }} / {{ text(row.evidence_refs?.local_self_correlation?.limit) }}</td>
          <td>{{ row.policy_current===false?'策略已过期':row.policy_current===true?'策略一致':'版本待核验' }}
            · {{ row.evidence_origin==='OFFLINE_DOMAIN_MOCK'?'模拟':row.qualified===true?'服务端符合':row.qualified===false?'不符合':'未判定' }}</td>
          <td class="wrap">失败：{{ (row.failures||[]).join('、')||'—' }}；待补：{{ (row.pending||[]).join('、')||'—' }}</td>
          <td><details><summary>审核 / 证据明细</summary><pre class="detail">{{ refs(row) }}</pre></details></td>
        </tr></tbody>
      </table>
    </div>
    <div v-if="rows" class="audit-controls">
      <span>共 {{ rows.total }} 条 · 第 {{ rows.page }}/{{ rows.total_pages }} 页</span>
      <button :disabled="busy || page<=1" @click="go(1)">首页</button>
      <button :disabled="busy || page<=1" @click="go(page-1)">上页</button>
      <button :disabled="busy || page>=rows.total_pages" @click="go(page+1)">下页</button>
      <button :disabled="busy || page>=rows.total_pages" @click="go(rows.total_pages)">末页</button>
    </div>
  </StatePanel>

</template>
