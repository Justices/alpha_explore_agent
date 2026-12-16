<script setup>
import {readPrestudyResults} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
const props=defineProps({taskId:{type:String,required:true}})
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readPrestudyResults(props.taskId,args))
const columns=[{key:'field_id',label:'Field ID',required:true},{key:'dataset_id',label:'Dataset'},{key:'batch_id',label:'诊断批次'},{key:'status',label:'证据状态'},{key:'diagnostics',label:'六维诊断'}]
</script>
<template>
  <StatePanel title="字段预研 · 冻结诊断证据" :empty="false">
    <p class="notice">只展示本任务已封存并核对的字段诊断。未封存或不一致的证据不当作完成；诊断不产生生产 Alpha，不是收益或资格证明。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Field / Dataset / 批次 / 状态" sort-label="批次" @search="search" @order="order" @refresh="refresh"/>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <p v-if="result?.unreadable_count" class="notice warn-text">未核验记录 {{result.unreadable_count}} 项。</p>
    <p v-if="result&&!items.length">本任务尚无可展示诊断证据。</p>
    <DataTable v-if="items.length" :columns="columns" :rows="items" row-key="id" layout-key="prestudy-results" label="字段诊断结果">
      <template #cell-status="{row}">{{row.status}}</template>
      <template #cell-diagnostics="{row}"><details v-if="row.field_id"><summary>诊断维度</summary><div v-for="(value,key) in row.diagnostics" :key="key"><strong>{{key}}</strong> · {{value.status||'未知'}}<pre class="detail">{{JSON.stringify(value,null,2)}}</pre></div></details><span v-else>未核验</span></template>
      <template #detail="{row}"><details v-if="row.profile_sha256"><summary>批次证据</summary><p>新探针 {{row.batch_new_probes}} · 复用 {{row.batch_reused_probes}}（均为批次总量，不按字段累加）</p><pre class="detail">{{JSON.stringify({profile_sha256:row.profile_sha256,scope:row.scope,skipped:row.batch_skipped},null,2)}}</pre></details></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
    <RouterLink to="/data/fields">查看账号本地字段画像</RouterLink>
  </StatePanel>
</template>
