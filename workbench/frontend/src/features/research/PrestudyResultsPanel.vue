<script setup>
import { ElAlert } from 'element-plus'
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
  {key:'diagnostics',label:'六维诊断'},{key:'progress',label:'诊断条件覆盖'},
  {key:'dataset_id',label:'Dataset'},
  {key:'status',label:'证据状态'},{key:'batch_id',label:'诊断批次',hiddenByDefault:true}]
</script>
<template>
  <StatePanel title="字段诊断结果" :empty="false">
    <p class="notice" v-if="result?.diagnostic_summary?.fields">
      本任务已核验 {{result.diagnostic_summary.fields}} 个字段，六维诊断条件齐全 {{result.diagnostic_summary.complete}} 个，
      未齐全 {{result.diagnostic_summary.fields-result.diagnostic_summary.complete}} 个。
      <span v-if="result.diagnostic_summary.unverified_batches">另有 {{result.diagnostic_summary.unverified_batches}} 个批次待核验。</span>
    </p>
    <p class="notice">仅展示本次任务封存的证据。补测结果在新任务中查看，诊断不代表 Alpha 收益或资格。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Field / Dataset / 批次 / 状态" sort-label="批次" @search="search" @order="order" @refresh="refresh"/>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="result?.unreadable_count" class="notice warn-text">未核验记录 {{result.unreadable_count}} 项。</p>
    <p v-if="result&&!items.length">本任务尚无可展示诊断证据。</p>
    <DataTable stack-on-mobile v-if="items.length" :columns="columns" :rows="items" row-key="id" layout-key="prestudy-results" label="字段诊断结果">
      <template #cell-field_id="{row}"><div class="fd-field-id"><strong>{{row.field_id||'等待字段证据'}}</strong><div class="muted">{{row.description}}</div></div></template>
      <template #cell-status="{row}">{{statusText(row.status)}}</template>
      <template #cell-progress="{row}">
        <span v-if="row.diagnostic_progress?.total" :class="{'warn-text':row.diagnostic_progress.status!=='COMPLETE'}">
          {{row.diagnostic_progress.status==='COMPLETE'?'已齐全':'未完成'}}
          {{row.diagnostic_progress.measured+row.diagnostic_progress.catalog}} / {{row.diagnostic_progress.total}}
        </span>
        <span v-else>待核验</span>
      </template>
      <template #cell-diagnostics="{row}">
        <FieldDiagnostics v-if="row.field_id && row.status==='FIELD_PRESTUDY_COMPLETE'" :row="row"/>
        <span v-else>{{row.status==='PENDING_EVIDENCE'?'等待批次封存':'证据未核验'}}</span>
      </template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
    <RouterLink to="/data/fields">查看账号本地字段画像</RouterLink>
  </StatePanel>
</template>
