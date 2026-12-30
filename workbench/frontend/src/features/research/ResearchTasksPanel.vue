<script setup>
import { ElAlert, ElButton, ElOption, ElSelect } from 'element-plus'
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import TaskIdentity from './TaskIdentity.vue'
import TaskState from './TaskState.vue'
import TaskSlots from './TaskSlots.vue'
import TaskDeleteDialog from './TaskDeleteDialog.vue'
import {localTime} from '../../shared/ui/research-labels.js'
import {recallQuery,rememberQuery} from '../../shared/state/query-memory.js'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {readTaskPage,readTaskDetail} from '../../shared/api/research.js'
const store=useWorkbenchStore()
const kind=ref(recallQuery('task-kind','all'))
const deletion=ref(null), checking=ref(''), deleteError=ref(''), notice=ref('')
const deleting=computed(()=>!!checking.value || !!deletion.value)
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh,invalidate}=
  usePagedQuery(args=>readTaskPage({...args,kind:kind.value}),{
    key:'tasks',interval:2500,canRefresh:()=>!deleting.value
  })
watch(kind,value=>{rememberQuery('task-kind',value);invalidate();go(1)})
watch(()=>store.refreshVersion,()=>{if(!loading.value && !deleting.value)refresh()})
const lifecycle=new AbortController()
onBeforeUnmount(()=>lifecycle.abort())

async function requestDeletion(row) {
  if (!row.can_request_delete || deleting.value || error.value) return
  checking.value=row.task_id
  deleteError.value=notice.value=''
  try {
    const detail=await readTaskDetail(row.task_id,{signal:lifecycle.signal,overview:true})
    if (lifecycle.signal.aborted) return
    if (!detail.available_actions.includes('delete') ||
        !row.action_launch_id || !row.action_revision || detail.action_launch_id !== row.action_launch_id ||
        detail.action_revision !== row.action_revision || error.value ||
        !items.value.some(item=>item.task_id===row.task_id && item.action_revision===row.action_revision && item.action_launch_id===row.action_launch_id && item.can_request_delete)) {
      throw new Error('任务状态已变化，请核对刷新后的列表。')
    }
    deletion.value=detail
  } catch (e) {
    if (!lifecycle.signal.aborted) deletionFailed(e.message)
  } finally {
    checking.value=''
  }
}

function deletionFailed(reason) {
  deletion.value=null
  deleteError.value=reason
  refresh()
}
function deleted() {
  deletion.value=null
  notice.value='任务已删除。'
  invalidate()
  refresh()
}

const columns=[
  {key:'identity',label:'任务名称与范围',required:true,class:'wrap'},
  {key:'status',label:'执行状态与结果',required:true},
  {key:'capacity',label:'回测槽位'},
  {key:'time',label:'更新时间（本地）'},
  {key:'task_id',label:'任务编号',class:'mono',hiddenByDefault:true},
  {key:'next',label:'操作',required:true}
]
</script>
<template>
  <TaskDeleteDialog v-if="deletion" :row="deletion" @cancel="deletion=null" @failed="deletionFailed" @deleted="deleted" />
  <StatePanel title="任务列表">
    <template #actions><RouterLink to="/tasks/history">历史研究证据</RouterLink></template>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading && !result" placeholder="任务名称、数据集、地区、编号或状态" sort-label="更新时间" @search="search" @order="order" @refresh="refresh">
      <div class="filter-kind">
        <span>任务类别</span>
        <ElSelect v-model="kind" aria-label="任务类别">
          <ElOption label="全部" value="all"/>
          <ElOption label="Alpha 研究" value="alpha"/>
          <ElOption label="认知" value="cognition"/>
          <ElOption label="字段预研" value="prestudy"/>
        </ElSelect>
      </div>
    </FilterBar>
    <ElAlert v-if="deleteError" type="error" :title="deleteError" show-icon @close="deleteError=''" />
    <p v-if="notice" role="status" class="notice">{{notice}}</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="'读取失败，已有结果可能陈旧：' + error" />
    <p v-else-if="loading&&!result" class="notice">正在读取任务…</p>
    <p v-if="result&&!items.length" class="notice">没有匹配的任务。可以调整筛选条件或新建研究。</p>
    <DataTable v-if="items.length" stack-on-mobile :columns="columns" :rows="items" row-key="task_id" layout-key="task-list-v2" label="研究任务">
      <template #cell-identity="{row}"><TaskIdentity :row="row" /></template>
      <template #cell-status="{row}"><TaskState :row="row"/></template>
      <template #cell-capacity="{row}"><TaskSlots :row="row"/></template>
      <template #cell-time="{row}">
        <span :title="row.updated_at||row.created_at">{{ localTime(row.updated_at||row.created_at) }}</span>
        <div v-if="!row.updated_at && row.created_at" class="muted">创建时间</div>
      </template>
      <template #cell-next="{row}">
        <div class="task-actions">
          <RouterLink :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink>
          <ElButton v-if="row.can_request_delete" type="danger" link :loading="checking===row.task_id"
            :disabled="deleting || !!error" @click="requestDeletion(row)">删除任务</ElButton>
        </div>
        <div v-if="row.contract_compatible===false" class="muted">旧执行契约</div>
      </template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize" />
  </StatePanel>
</template>

<style scoped>
.task-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; }
</style>
