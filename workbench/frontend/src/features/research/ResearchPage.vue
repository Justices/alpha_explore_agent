<script setup>
import { computed } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import ResearchLaunchPanel from './ResearchLaunchPanel.vue'
import ResearchTasksPanel from './ResearchTasksPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import LaunchMonitorPanel from './LaunchMonitorPanel.vue'
import { taskGroups } from './research.js'
import './research.css'

const props = defineProps({mode:{type:String,default:'launch'}})
const store = useWorkbenchStore()
const groups = computed(() => taskGroups(store.agent).filter(group=>group.name!=='Regular Campaign'))
</script>
<template>
  <template v-if="props.mode==='launch'">
    <ResearchLaunchPanel />
    <p class="notice"><RouterLink to="/tasks">查看任务监督器、Campaign、回执及恢复操作</RouterLink></p>
  </template>
  <template v-else>
  <LaunchMonitorPanel />
  <CampaignsPanel />
  <ResearchTasksPanel />
  <ResearchEvidencePanel />
  <StatePanel title="Agent 领域研究记录" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!store.agent">
    <template v-for="group in groups" :key="group.name">
      <h3 class="subheading">{{ group.name }}（{{ group.rows.length }}）</h3>
      <p v-if="!group.rows.length" class="notice">未发现此类研究记录。</p>
      <div v-else class="scroll"><table>
        <thead><tr><th>研究 ID</th><th>状态</th><th>恢复标记</th><th>错误 / 阻塞</th></tr></thead>
        <tbody><tr v-for="(row, index) in group.rows" :key="row.id + index">
          <td class="mono">{{ row.id }}</td>
          <td>{{ row.status }} <span v-if="!row.compatible" class="tag warn">旧执行契约</span></td>
          <td>{{ row.resumable && row.compatible ? '后端标记可恢复' : '未确认可恢复' }}</td>
          <td class="wrap">{{ row.error || '—' }}</td>
        </tr></tbody>
      </table></div>
    </template>
  </StatePanel>
  </template>
</template>
