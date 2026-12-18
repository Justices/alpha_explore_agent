<script setup>
import {ref, watch} from 'vue'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {readAgentStatus} from '../../shared/api/workbench.js'
import EvaluationList from './EvaluationList.vue'
import './audit.css'

const store=useWorkbenchStore()
const kind=ref('candidate'), policyOpen=ref(false)
const policy=ref(null), loading=ref(false), error=ref('')
watch([policyOpen,()=>store.refreshVersion],async ([open],_,onCleanup)=>{
  policy.value=null
  if(!open)return
  const controller=new AbortController()
  onCleanup(()=>controller.abort())
  loading.value=true
  error.value=''
  try{
    const result=await readAgentStatus({view:'policy',signal:controller.signal})
    if(!controller.signal.aborted && result.qualification_policy?.status==='available')policy.value=result.qualification_policy
  }catch(e){
    if(!controller.signal.aborted)error.value=e.message
  }finally{
    if(!controller.signal.aborted)loading.value=false
  }
})
</script>
<template>
  <nav class="domain-tabs" aria-label="审核历史类型">
    <button :aria-current="kind==='candidate'?'page':undefined" @click="kind='candidate'">Candidate 审核</button>
    <button :aria-current="kind==='preferred'?'page':undefined" @click="kind='preferred'">Preferred 复核</button>
  </nav>
  <EvaluationList :kind="kind" :key="kind"/>
  <details @toggle="policyOpen=$event.target.open">
    <summary>查看当前审核策略</summary>
    <p>先核对 RA 终态与失败项，再检查本地自相关、平台相关性与组内冲突，最后审核候选和优选资格。历史记录保留原审核结论。</p>
    <p v-if="loading" role="status">正在读取策略…</p>
    <p v-else-if="error" class="error" role="alert">{{error}}</p>
    <template v-else-if="policy">
      <p>当前版本 {{policy.version||'未标注'}}</p>
      <details><summary>完整策略参数</summary><pre class="detail">{{JSON.stringify(policy,null,2)}}</pre></details>
    </template>
    <p v-else>当前策略不可用。</p>
  </details>
</template>
