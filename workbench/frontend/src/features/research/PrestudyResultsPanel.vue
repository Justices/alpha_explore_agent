<script setup>
import FieldDiagnostics from '../../shared/catalog/FieldDiagnostics.vue'
import {statusText} from '../../shared/catalog/field-diagnostics.js'
import {readPrestudyResults} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
const props=defineProps({taskId:{type:String,required:true}})
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readPrestudyResults(props.taskId,args))
const columns=[{key:'field_id',label:'Field ID',required:true,class:'wrap'},
  {key:'diagnostics',label:'六维诊断'},{key:'dataset_id',label:'Dataset'},
  {key:'status',label:'证据状态'},{key:'batch_id',label:'诊断批次'}]
</script>
<template>
  <StatePanel title="字段预研 · 冻结诊断证据" :empty="false">
    <p class="notice">只展示本任务已封存并核对的字段诊断。未封存或不一致的证据不当作完成；诊断不产生生产 Alpha，不是收益或资格证明。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Field / Dataset / 批次 / 状态" sort-label="批次" @search="search" @order="order" @refresh="refresh"/>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <p v-if="result?.unreadable_count" class="notice warn-text">未核验记录 {{result.unreadable_count}} 项。</p>
    <p v-if="result&&!items.length">本任务尚无可展示诊断证据。</p>
    <DataTable v-if="items.length" :columns="columns" :rows="items" row-key="id" layout-key="prestudy-results" label="字段诊断结果">
      <template #cell-field_id="{row}"><div class="fd-field-id"><strong>{{row.field_id||'等待字段证据'}}</strong><div class="muted">{{row.description}}</div></div></template>
      <template #cell-status="{row}">{{statusText(row.status)}}</template>
      <template #cell-diagnostics="{row}">
        <FieldDiagnostics v-if="row.field_id && row.status==='FIELD_PRESTUDY_COMPLETE'" :row="row"/>
        <span v-else>{{row.status==='PENDING_EVIDENCE'?'等待批次封存':'证据未核验'}}</span>
      </template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
    <RouterLink to="/data/fields">查看账号本地字段画像</RouterLink>
  </StatePanel>
</template>
