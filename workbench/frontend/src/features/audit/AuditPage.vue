<script setup>
import { computed } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
const store = useWorkbenchStore()
const items = computed(() => Array.isArray(store.agent?.candidate_evaluations) ? store.agent.candidate_evaluations : [])
</script>

<template>
  <div class="notice">此页仅展示已有审核证据，绝不在浏览器内重新判定 RA、Correlation、Candidate 或 Preferred。</div>
  <StatePanel title="Candidate 审核记录 · 证据投影" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!store.agent || !items.length">
    <div class="scroll"><table><thead><tr>
      <th>Alpha</th><th>工作流</th><th>审查状态</th><th>RA fail count</th><th>Sharpe</th><th>Turnover</th><th>失败项</th><th>待补证据</th>
    </tr></thead><tbody>
      <tr v-for="(item, index) in items" :key="item.alpha_id || index">
        <td class="mono">{{ item.alpha_id || '—' }}</td><td>{{ item.workflow || '—' }}</td>
        <td>{{ item.status || '未知' }}</td>
        <td>{{ item.ra_fail_count ?? '未取得' }}</td>
        <td>{{ item.metrics?.sharpe ?? '—' }}</td><td>{{ item.metrics?.turnover ?? '—' }}</td>
        <td class="wrap">{{ Array.isArray(item.failures) ? item.failures.join('、') || '—' : '未知' }}</td>
        <td class="wrap">{{ Array.isArray(item.pending) ? item.pending.join('、') || '—' : '未知' }}</td>
      </tr>
    </tbody></table></div>
  </StatePanel>
  <p class="notice">完整审核列表、相关性详情、Preferred 复核和指标对比请使用 <a href="/">旧版完整工作台</a>。</p>
</template>
