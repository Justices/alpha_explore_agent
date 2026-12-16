<script setup>
import { computed, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import EvaluationList from './EvaluationList.vue'
import './audit.css'
const store=useWorkbenchStore()
const kind=ref('candidate')
const policy=computed(()=>store.agent?.qualification_policy?.status==='available'?store.agent.qualification_policy:null)
</script>
<template>
  <p class="notice">共同审核顺序：终态 RA 且 fail count = 0 → 本地自相关预检 → 平台 PC / SC 与组内相关性 → Candidate 审计 → Preferred 复核。任何未知或缺失证据保持待补，不在 UI 重算资格。</p>
  <StatePanel title="当前 Agent 审核策略" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!policy">
    <pre class="detail">{{ JSON.stringify({version:policy.version,policy_sha256:policy.policy_sha256,candidate:policy.candidate,preferred:policy.preferred},null,2) }}</pre>
  </StatePanel>
  <nav class="domain-tabs" aria-label="审核历史类型"><button :aria-current="kind==='candidate'?'page':undefined" @click="kind='candidate'">Candidate 审核</button><button :aria-current="kind==='preferred'?'page':undefined" @click="kind='preferred'">Preferred 复核</button></nav>
  <EvaluationList :kind="kind" :key="kind" />
  <p class="notice">历史审核列表按服务端分页与排序，无新资格判断。手工 Alpha 记录及其指标/证据在“手工记录”页维护；这里仅展示 Agent 服务端审核历史。</p>
</template>
