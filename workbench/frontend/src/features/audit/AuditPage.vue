<script setup>
import { ElAlert, ElButton } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import StructuredDetail from '../../shared/ui/StructuredDetail.vue'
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
    <ElButton text :aria-current="kind==='candidate'?'page':undefined" @click="kind='candidate'">Candidate 审核</ElButton>
    <ElButton text :aria-current="kind==='preferred'?'page':undefined" @click="kind='preferred'">Preferred 复核</ElButton>
  </nav>
  <EvaluationList :kind="kind" :key="kind"/>
  <OnDemandDetails @toggle="policyOpen=$event" label="查看当前审核策略">
    <p>先核对 RA 终态与失败项，再检查本地自相关、平台相关性与组内冲突，最后审核候选和优选资格。历史记录保留原审核结论。</p>
    <p v-if="loading" role="status">正在读取策略…</p>
    <ElAlert v-else-if="error" type="error" :closable="false" show-icon :title="error" />
    <template v-else-if="policy">
      <StructuredDetail
        :items="[
          {label:'策略版本',value:policy.version||'未标注',mono:true},
          {label:'状态',value:policy.status||'available'}
        ]"
        :raw="policy"
        raw-label="完整策略参数（原始 JSON）"
      />
    </template>
    <p v-else>当前策略不可用。</p>
  </OnDemandDetails>
</template>
