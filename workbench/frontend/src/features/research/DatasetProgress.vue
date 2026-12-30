<script setup>
import { ElAlert } from 'element-plus'
import { readCampaignDetail } from '../../shared/api/research.js'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'
import { statusLabel } from '../../shared/ui/research-labels.js'
import DataTable from '../../shared/ui/DataTable.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'

const props=defineProps({campaignId:{type:String,required:true},taskId:{type:String,required:true}})
const {result,items,loading,error,query,direction,pageSize,go,search,order,resize,refresh} =
  usePagedQuery(options=>readCampaignDetail(props.campaignId,props.taskId,{...options,view:'subtasks'}),
    {initialDirection:'asc'})
const columns=[
  {key:'dataset_id',label:'Dataset',required:true,class:'wrap'},
  {key:'status',label:'调度状态',required:true},
  {key:'expected_visits',label:'预计访问次数'},
  {key:'attempt_limit',label:'尝试上限'},
  {key:'child_status',label:'优化分支'},
  {key:'reason',label:'原因',class:'wrap'}
]
</script>

<template>
  <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Dataset、状态或原因"
    sort-label="调度顺序" @search="search" @order="order" @refresh="refresh"/>
  <ElAlert v-if="error" type="error" :title="error" :closable="false" show-icon/>
  <p v-else-if="loading" role="status">正在读取数据集进度…</p>
  <p v-else-if="result && !items.length" role="status">没有匹配的数据集。</p>
  <DataTable v-if="!error && !loading && items.length" stack-on-mobile :columns="columns"
    :rows="items" row-key="subtask_id" label="各 Dataset 执行进度">
    <template #cell-status="{row}">{{statusLabel(row.status)}}</template>
    <template #cell-child_status="{row}">{{row.child_status ? statusLabel(row.child_status) : row.branch || '—'}}</template>
  </DataTable>
  <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
</template>
