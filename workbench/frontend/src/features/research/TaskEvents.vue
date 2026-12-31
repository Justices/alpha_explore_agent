<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElButton, ElInput, ElOption, ElSelect, ElSwitch, ElTag } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/switch/style/css'
import { readTaskEvents } from '../../shared/api/research.js'
import { useLatestRead } from '../../shared/state/useLatestRead.js'
import { localTime, statusLabel } from '../../shared/ui/research-labels.js'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

const props = defineProps({ row: { type: Object, required: true } })
const { result, loading, error, read } = useLatestRead()
const events = computed(() => result.value?.items)
const pageSize = ref(20)
const keyword = ref('')
const stageFilter = ref('')
const autoRefresh = ref(false)
const isActive = computed(() => ['queued', 'running', 'recovering', 'execution_unknown'].includes(props.row.status))

const stageOptions = computed(() => {
  const list = (events.value || [])
    .flatMap(event => [event.stage, event.kind].filter(value => typeof value === 'string' && value.trim() && value.length <= 60))
  return [...new Set(list)].sort()
})
const filteredEvents = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  const stage = stageFilter.value
  return (events.value || []).filter(event => {
    if (stage && event.stage !== stage && event.kind !== stage) return false
    if (!q) return true
    return [event.kind, event.stage, event.status, statusLabel(event.status), event.reason]
      .filter(Boolean).some(part => String(part).toLowerCase().includes(q))
  })
})
function tagTone(status) {
  const upper = String(status || '').toUpperCase()
  if (['FAILED', 'ERROR', 'BLOCKED', 'CONFLICT'].includes(upper)) return 'danger'
  if (['UNRESOLVED', 'EXECUTION_UNKNOWN', 'PENDING', 'PARTIAL', 'OUTCOME_UNKNOWN'].includes(upper)) return 'warning'
  if (['COMPLETE', 'COMPLETED', 'SUCCESS', 'READ_BACK'].includes(upper)) return 'success'
  return 'info'
}
function refresh(page) {
  const pageVersion = page ? result.value?.page_version : undefined
  return read(signal => readTaskEvents(props.row.task_id, { page, pageSize: pageSize.value, pageVersion, signal }))
}
let pollTimer = null
function stopTimer() {
  clearInterval(pollTimer)
  pollTimer = null
}
watch([autoRefresh, isActive], ([enabled, active]) => {
  stopTimer()
  if (enabled && active) {
    pollTimer = setInterval(() => {
      if (!document.hidden && !loading.value) refresh()
    }, 5000)
  }
})
onMounted(refresh)
onUnmounted(stopTimer)
</script>

<template>
  <StatePanel title="任务事件" :loading="loading && !events" :error="error">
    <template #actions>
      <div class="actions">
        <ElSwitch v-if="isActive" v-model="autoRefresh" active-text="自动刷新（5s）" aria-label="自动刷新事件" />
        <ElButton @click="refresh()" :disabled="loading">刷新事件</ElButton>
      </div>
    </template>
    <p>包含该任务各次启动的研究事件，按发生时间倒序显示。</p>
    <div v-if="events?.length" class="event-filters" :class="{ 'single-col': !stageOptions.length }">
      <ElInput v-model="keyword" type="search" clearable placeholder="筛选本页关键字（类型 / 阶段 / 原因）" aria-label="筛选本页事件" />
      <ElSelect v-if="stageOptions.length" v-model="stageFilter" clearable placeholder="全部类型 / 阶段" aria-label="按类型或阶段筛选">
        <ElOption v-for="option in stageOptions" :key="option" :label="option" :value="option" />
      </ElSelect>
    </div>
    <p v-if="events && !events.length">暂无事件。</p>
    <p v-else-if="events && !filteredEvents.length" class="notice">本页没有匹配当前筛选条件的事件。</p>
    <ol v-else class="event-list">
      <li v-for="event in filteredEvents" :key="event.id">
        <span class="event-time">{{ localTime(event.occurred_at) }}</span>
        <div class="event-body">
          <ElTag v-if="event.status" :type="tagTone(event.status)" size="small" round>{{ statusLabel(event.status) }}</ElTag>
          <span class="event-text">{{ [event.kind, event.stage, event.reason].filter(Boolean).join(' · ') || '—' }}</span>
        </div>
      </li>
    </ol>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="refresh"
      @size="pageSize=$event;refresh()" />
    <OnDemandDetails v-if="events" label="原始事件">
      <pre class="detail">{{ JSON.stringify(events, null, 2) }}</pre>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.event-filters {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(160px, 240px);
  gap: 10px;
  padding: 4px 17px 12px;
}
.event-filters.single-col {
  grid-template-columns: minmax(0, 1fr);
}
.event-list {
  list-style: none;
  padding: 0;
  margin: 0 17px;
}
.event-list li {
  border-top: 1px solid var(--border-subtle);
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 16px;
  padding: 10px 0;
}
.event-time {
  font-size: 12px;
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--text-secondary);
  flex: 0 0 auto;
}
.event-body {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  flex: 1 1 250px;
  min-width: 0;
}
.event-text {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  min-width: 0;
}
@media (max-width: 600px) {
  .event-filters {
    grid-template-columns: minmax(0, 1fr);
    padding-inline: 12px;
  }
  .event-list {
    margin-inline: 12px;
  }
}
</style>
