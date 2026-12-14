<script setup>
import { computed } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { taskGroups } from './research.js'
const store = useWorkbenchStore()
const groups = computed(() => taskGroups(store.agent))
</script>

<template>
  <StatePanel title="真实研究任务 · 只读" :error="store.errors.agent" :loading="store.loading && !store.agent" :empty="!store.agent">
    <template v-for="group in groups" :key="group.name">
      <h3 class="subheading">{{ group.name }}（{{ group.rows.length }}）</h3>
      <p v-if="!group.rows.length" class="notice">未发现此类任务记录。</p>
      <div v-else class="scroll">
        <table><thead><tr><th>研究 ID</th><th>状态</th><th>恢复标记</th><th>错误/阻塞</th></tr></thead>
          <tbody>
            <tr v-for="(item, index) in group.rows" :key="item.id + index">
              <td class="mono">{{ item.id }}</td>
              <td>{{ item.status }}<span v-if="!item.compatible" class="tag warn">历史契约</span></td>
              <td>{{ item.resumable && item.compatible ? '服务端标记可恢复' : '未确认可恢复' }}</td>
              <td class="wrap">{{ item.error || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </StatePanel>
  <StatePanel title="启动历史" :error="store.errors.launches" :loading="store.loading && !store.launches" :empty="!store.launches || !store.launches.length">
    <div class="scroll"><table><thead><tr><th>启动 ID</th><th>类型</th><th>状态</th><th>Campaign</th></tr></thead>
      <tbody><tr v-for="(item, index) in store.launches || []" :key="item.launch_id || index">
        <td class="mono">{{ item.launch_id || '—' }}</td><td>{{ item.workflow || '—' }}</td>
        <td>{{ item.status || '未知' }}</td><td class="mono">{{ item.campaign_id || '—' }}</td>
      </tr></tbody>
    </table></div>
  </StatePanel>
  <p class="notice">启动、停止、恢复、删除和新建研究仍在 <a href="/">旧版完整工作台</a> 操作；Vue 试行版未暴露写接口。</p>
</template>
