<script setup>
import { ElAlert } from 'element-plus'
import { watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'
import { readRuntimePage } from '../../shared/api/research.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { researchEvidenceRows } from './research-evidence.js'
const props=defineProps({taskId:{type:String,default:''}})
const store=useWorkbenchStore()
async function read(args) {
  const page=await readRuntimePage({...args,taskId:props.taskId})
  return {...page,items:researchEvidenceRows(page.items)}
}
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=
  usePagedQuery(read,{key:props.taskId?'':'project-runtime-evidence',interval:30000})
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
const columns=[
  {key:'kind',label:'工作流',required:true},{key:'sourceAlphaId',label:'来源 Alpha'},
  {key:'scope',label:'范围'},{key:'status',label:'运行状态'},{key:'taskStatus',label:'所属任务状态'},
  {key:'batches',label:'批次完成 / 尝试'},{key:'objective',label:'研究目标',class:'wrap',hiddenByDefault:true},
  {key:'updated',label:'更新时间'},{key:'actions',label:'相关记录',required:true}
]
</script>
<template>
  <StatePanel title="Super / Optimization 执行证据" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="研究 ID / Alpha / Task / 状态 / Region" sort-label="更新时间" @search="search" @order="order" @refresh="refresh" />
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="loading&&!result" class="notice">正在读取执行证据页…</p>
    <p v-if="result&&!items.length" class="notice">当前查询没有匹配的 Super / Optimization 执行证据。</p>
    <DataTable v-if="items.length" stack-on-mobile :columns="columns" :rows="items" row-key="id" layout-key="runtime-runs" label="执行证据">
      <template #cell-kind="{row}">{{ row.kind }}<div class="mono muted" :title="row.id">{{ row.id.slice(0,8) }}</div></template>
      <template #cell-batches="{row}">{{ row.completed ?? '未知' }} / {{ row.attempts ?? '未知' }}</template>
      <template #cell-actions="{row}">
        <div class="actions">
          <RouterLink v-if="!props.taskId" :to="{name:'task-detail',params:{taskId:row.taskId}}">查看任务</RouterLink>
          <RouterLink :to="{name:'simulation-results',query:{task_id:row.taskId}}">任务回测成果</RouterLink>
        </div>
      </template>
      <template #detail="{row}"><OnDemandDetails label="查看原始运行记录"><pre class="detail">{{ JSON.stringify(row.record,null,2) }}</pre></OnDemandDetails></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize" />
  </StatePanel>
</template>
