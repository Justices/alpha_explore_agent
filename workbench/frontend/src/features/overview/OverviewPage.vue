<script setup>
import { computed,watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { overviewCounts, summaryRows } from './overview.js'
import {readRecordPage} from '../../shared/api/records.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'

const store = useWorkbenchStore()
const {result:manualPage,items:manualRows,error:manualError,loading:manualLoading,refresh:refreshManual}=usePagedQuery(args=>readRecordPage('cases',args))
const counts = computed(() => overviewCounts(manualPage.value, store.agent))
watch(()=>store.refreshVersion,()=>{if(!manualLoading.value)refreshManual()})
const rows = computed(() => summaryRows(store.agent))
</script>

<template>
  <div class="stats">
    <div v-for="card in counts" :key="card.label" class="stat">
      <span>{{ card.label }}</span><strong>{{ card.value }}</strong>
    </div>
  </div>
  <StatePanel title="Agent 研究状态 · 只读" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!store.agent || !rows.length">
    <p class="notice">有界状态预览（各来源最多 20 条） · <RouterLink to="/tasks">完整任务与执行证据</RouterLink> · <RouterLink to="/audit">完整审核历史</RouterLink>。</p>
    <div class="scroll">
      <table><thead><tr><th>类型</th><th>研究 ID</th><th>实际状态</th></tr></thead>
        <tbody>
          <tr v-for="(row, index) in rows" :key="row.kind + row.id + index">
            <td>{{ row.kind }}</td><td class="mono">{{ row.id }}</td><td>{{ row.status }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </StatePanel>
  <StatePanel title="手工研究记录" :error="manualError" :loading="manualLoading&&!manualPage" :empty="!manualRows.length">
    <p class="notice">最多 20 条预览 · <RouterLink to="/records">进入手工记录中心</RouterLink></p>
    <div class="cards">
      <article v-for="item in manualRows" :key="item.id" class="card">
        <h3>{{ item.name || item.id || '未命名' }}</h3>
        <p>{{ item.workflow }} · {{ item.region || '区域待解析' }} · {{ item.phase || '阶段未记录' }}</p>
        <p>{{ item.objective || '研究目标待补' }}</p>
      </article>
    </div>
  </StatePanel>
</template>
