<script setup>
import {ref,watch} from 'vue'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {readTaskPage} from '../../shared/api/research.js'
const store=useWorkbenchStore()
const kind=ref('all')
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readTaskPage({...args,kind:kind.value}),{key:'tasks',interval:2500})
watch(kind,()=>go(1))
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
const columns=[{key:'identity',label:'任务类型 / ID',required:true},{key:'scope',label:'已记录范围'},{key:'status',label:'状态 / 回执'},{key:'capacity',label:'槽位 / 在途'},{key:'time',label:'更新时间'},{key:'next',label:'下一步',required:true}]
const labels={regular:'Regular',super:'Super',optimization:'Alpha 优化',data_cognition:'数据认知',research_cognition:'研究认知',regular_plan:'Regular 预检',super_plan:'Super 预检',optimization_plan:'优化预检'}
const name=row=>row.task_kind==='prestudy'?'字段预研':labels[row.workflow]||row.workflow||'未知'
const states={queued:'待执行',running:'运行中',recovering:'恢复中',execution_unknown:'执行状态待核对',exited:'进程已退出',cancelled:'已取消'}
</script>
<template>
  <StatePanel title="研究任务" :empty="false">
    <div class="actions"><label>任务类别<select v-model="kind"><option value="all">全部</option><option value="alpha">Alpha 研究</option><option value="cognition">认知</option><option value="prestudy">字段预研</option><option value="plan">计划预检</option></select></label></div>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Task / Launch / 工作流 / 状态 / 范围" sort-label="创建时间" @search="search" @order="order" @refresh="refresh" />
    <p v-if="error" class="notice error" role="alert">读取失败，已有结果可能陈旧：{{error}}</p>
    <p v-else-if="loading&&!result" class="notice">正在读取任务…</p>
    <p v-if="result?.enabled===false" class="notice">监督器未启用；显示持久状态。</p>
    <p v-if="result&&!items.length" class="notice">没有匹配任务。</p>
    <DataTable v-if="items.length" :columns="columns" :rows="items" row-key="task_id" layout-key="task-list-v2" label="研究任务">
      <template #cell-identity="{row}"><strong>{{name(row)}}</strong><div class="mono muted">{{row.task_id}}</div></template>
      <template #cell-scope="{row}"><div>{{[row.task_scope?.region,row.task_scope?.delay!=null?'D'+row.task_scope.delay:null,row.task_scope?.universe].filter(Boolean).join(' / ')||'未记录'}}</div><div class="muted">{{row.task_scope?.dataset||row.task_scope?.category||row.task_scope?.alpha_id||'范围由任务约束确定'}}</div></template>
      <template #cell-status="{row}">{{states[row.status]||row.status||'未知'}}<div class="muted">{{row.outcome?.result_status||row.outcome?.status||'业务结果待核实'}}</div><span v-if="row.stop_requested" class="tag warn">已请求停止</span></template>
      <template #cell-capacity="{row}">{{row.reserved_slots??'未知'}} / {{row.slots??'未知'}} · {{row.pending_simulations??'未知'}}</template>
      <template #cell-time="{row}">{{row.updated_at||row.created_at||'未知'}}</template>
      <template #cell-next="{row}"><RouterLink :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink><div v-if="row.contract_compatible===false" class="muted">旧执行契约</div></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize" />
  </StatePanel>
</template>
