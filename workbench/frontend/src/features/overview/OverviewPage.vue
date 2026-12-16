<script setup>
import { computed,watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { overviewCounts, summaryRows } from './overview.js'
import {readRecordPage} from '../../shared/api/records.js'
import {readTaskPage} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'

const store = useWorkbenchStore()
const {result:manualPage,items:manualRows,error:manualError,loading:manualLoading,refresh:refreshManual}=usePagedQuery(args=>readRecordPage('cases',args))
const {result:taskPage,items:taskRows,error:taskError,loading:taskLoading,refresh:refreshTasks}=usePagedQuery(args=>readTaskPage({...args,page:1,pageSize:10}),{interval:0})
const counts = computed(() => overviewCounts(manualPage.value, store.agent))
watch(()=>store.refreshVersion,()=>{if(!manualLoading.value)refreshManual();if(!taskLoading.value)refreshTasks()})
const rows = computed(() => summaryRows(store.agent))
</script>

<template>
  <div class="stats">
    <div v-for="card in counts" :key="card.label" class="stat">
      <span>{{ card.label }}</span><strong>{{ card.value }}</strong>
    </div>
  </div>
  <StatePanel title="近期受管任务与公共容量 · 只读" :error="taskError" :loading="taskLoading&&!taskPage" :empty="false">
    <p>受管任务 {{taskPage?.total??'未知'}} · 已分配槽位 {{taskPage?.scheduler?.reserved??'未知'}} / {{taskPage?.scheduler?.limit??'未知'}} · 平台在途 {{taskPage?.platform?.pending??'未知'}} · {{taskPage?.queue_paused?'队列暂停':taskPage?'队列未暂停':'队列状态未知'}}</p>
    <p class="notice">最近十条任务预览，不是全量异常统计。<RouterLink to="/tasks">查看全部受管任务</RouterLink> · <RouterLink to="/system">运行管理</RouterLink></p>
    <div v-if="taskRows.length" class="scroll"><table><thead><tr><th>任务</th><th>状态</th><th>业务结果</th><th>更新时间</th></tr></thead><tbody><tr v-for="row in taskRows" :key="row.task_id"><td><RouterLink :to="{name:'task-detail',params:{taskId:row.task_id}}">{{row.workflow}} / {{row.task_id}}</RouterLink></td><td>{{row.status}}<span v-if="row.status==='execution_unknown'" class="tag warn">待核对</span></td><td>{{row.outcome?.result_status||row.outcome?.status||'未知'}}</td><td>{{row.updated_at||'未知'}}</td></tr></tbody></table></div>
  </StatePanel>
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
