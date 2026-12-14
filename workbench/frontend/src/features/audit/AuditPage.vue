<script setup>
import { computed } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import EvaluationList from './EvaluationList.vue'
import './audit.css'
const store=useWorkbenchStore()
const policy=computed(()=>store.agent?.qualification_policy?.status==='available'?store.agent.qualification_policy:null)
const facts=computed(()=>Array.isArray(store.agent?.candidate_evaluations)?store.agent.candidate_evaluations:[])
</script>
<template>
  <p class="notice">共同审核顺序：终态 RA 且 fail count = 0 → 本地自相关预检 → 平台 PC / SC 与组内相关性 → Candidate 审计 → Preferred 复核。任何未知或缺失证据保持待补，不在 UI 重算资格。</p>
  <StatePanel title="当前 Agent 审核策略" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!policy">
    <pre class="detail">{{ JSON.stringify({version:policy.version,policy_sha256:policy.policy_sha256,candidate:policy.candidate,preferred:policy.preferred},null,2) }}</pre>
  </StatePanel>
  <StatePanel title="最新已记录的审核证据" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!facts.length">
    <div class="scroll"><table><thead><tr><th>Alpha ID</th><th>工作流</th><th>审核状态</th><th>RA fail count</th><th>Sharpe</th><th>待补证据</th></tr></thead>
      <tbody><tr v-for="(row,index) in facts" :key="row.alpha_id || index">
        <td>{{ row.alpha_id || '—' }}</td><td>{{ row.workflow || '—' }}</td>
        <td>{{ row.status || '未知' }}</td><td>{{ row.ra_fail_count ?? '未知' }}</td>
        <td>{{ row.metrics?.sharpe ?? '—' }}</td><td>{{ (row.pending||[]).join('、') || '—' }}</td>
      </tr></tbody></table></div>
  </StatePanel>
  <EvaluationList kind="candidate" />
  <EvaluationList kind="preferred" />
  <p class="notice">历史审核列表按服务端分页与排序，无新资格判断。手工 Alpha 记录及其指标/证据在“手工记录”页维护；这里仅展示 Agent 服务端审核历史。</p>
</template>
