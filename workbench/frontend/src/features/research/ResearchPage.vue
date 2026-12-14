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

const store = useWorkbenchStore()
const groups = computed(() => taskGroups(store.agent))
</script>
<template>
  <ResearchLaunchPanel />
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
  <StatePanel title="本地启动历史" :error="store.errors.launches" :loading="store.loading && !store.launches" :empty="!store.launches || !store.launches.length">
    <div class="scroll"><table>
      <thead><tr><th>启动 ID</th><th>工作流</th><th>状态</th><th>关联 Campaign</th></tr></thead>
      <tbody><tr v-for="(item,index) in store.launches || []" :key="item.launch_id || index">
        <td class="mono">{{ item.launch_id || '—' }}</td><td>{{ item.workflow || '—' }}</td>
        <td>{{ item.status || '未知' }}</td><td>{{ item.campaign_id || '—' }}</td>
      </tr></tbody></table></div>
  </StatePanel>
  <p class="notice">Vue 版仍处于渐进迁移阶段；旧版完整工作台保留作为回滚入口。尚未完成全量表单、异常/空态、浏览器交互及跨平台回归前，不切换主入口。</p>
</template>
