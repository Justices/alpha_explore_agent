<script setup>
import { computed, ref, onMounted } from 'vue'
import { ElButton } from 'element-plus'
import { readTaskEvents } from '../../shared/api/research.js'
import { useLatestRead } from '../../shared/state/useLatestRead.js'
import { localTime, statusLabel } from '../../shared/ui/research-labels.js'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

const props = defineProps({row:{type:Object,required:true}})
const {result,loading,error,read} = useLatestRead()
const events=computed(()=>result.value?.items)
const pageSize=ref(20)
function refresh(page) {
  const pageVersion=page ? result.value?.page_version : undefined
  return read(signal=>readTaskEvents(props.row.task_id,{page,pageSize:pageSize.value,pageVersion,signal}))
}
onMounted(refresh)
</script>

<template>
  <StatePanel title="任务事件" :loading="loading" :error="error">
    <template #actions><ElButton @click="refresh()" :disabled="loading">刷新事件</ElButton></template>
    <p>包含该任务各次启动的研究事件，按发生时间倒序显示。</p>
    <p v-if="events && !events.length">暂无事件。</p>
    <ol v-else class="event-list">
      <li v-for="event in events" :key="event.id">
        <span class="muted">{{localTime(event.occurred_at)}}</span>
        <span>{{[event.kind,event.stage,event.status && statusLabel(event.status),event.reason].filter(Boolean).join(' · ')}}</span>
      </li>
    </ol>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="refresh"
      @size="pageSize=$event;refresh()" />
    <OnDemandDetails v-if="events" label="原始事件">
      <pre class="detail">{{JSON.stringify(events,null,2)}}</pre>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.event-list{list-style:none;padding:0;margin:0 17px}
.event-list li{border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:2px 18px;padding:10px 0}
.event-list .muted{font-size:13px;font-variant-numeric:tabular-nums}
.event-list span:last-child{flex:1 1 250px;overflow-wrap:anywhere;white-space:pre-wrap}
</style>
