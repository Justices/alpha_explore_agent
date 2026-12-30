<script setup>
import { computed } from 'vue'
import { ElAlert } from 'element-plus'
import { dimensions, reasonText, countText, timeText } from '../../shared/catalog/field-diagnostics.js'
import { scopeLabel } from '../../shared/ui/research-labels.js'
import { readPrestudyResults } from '../../shared/api/research.js'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'
import DataTable from '../../shared/ui/DataTable.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
const props=defineProps({taskId:{type:String,required:true},scope:Object})
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=
  usePagedQuery(args=>readPrestudyResults(props.taskId,args))
const scope=computed(()=>result.value?.scope || props.scope)
const dataset=computed(()=>scope.value?.dataset_id || scope.value?.dataset_ids?.[0])
const names=Object.fromEntries(dimensions.map(({key,name})=>[key,name]))
function profile(field) {
  const {region,delay,universe}=scope.value || {}
  if(!region || !universe || delay==null || !dataset.value)return null
  return {name:'fields',query:{region,delay,universe,dataset:dataset.value,field}}
}
const columns=[
  {key:'field_id',label:'Field ID',required:true,class:'wrap'},
  {key:'dimension',label:'诊断维度'},{key:'status',label:'观测状态'},
  {key:'counts',label:'多头 / 空头数'},{key:'updated_at',label:'记录时间'},
  {key:'expires_at',label:'有效期至',hiddenByDefault:true},
  {key:'batch_id',label:'诊断批次',hiddenByDefault:true},{key:'reason',label:'说明'}
]
</script>

<template>
  <StatePanel title="字段诊断结果" :empty="false">
    <p v-if="result" class="notice">{{dataset || '未记录数据集'}} · {{scopeLabel(scope)}} · 匹配 {{result.total}} 条诊断观测</p>
    <p class="notice">同一字段可以有多条观测。下表仅含本任务的记录，六维汇总及后续补测请查看当前字段画像。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Field / 维度 / 批次 / 状态" sort-label="记录时间" @search="search" @order="order" @refresh="refresh"/>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="result&&!items.length">当前查询没有匹配的诊断观测。</p>
    <DataTable stack-on-mobile v-if="items.length" :columns="columns" :rows="items" row-key="id" layout-key="prestudy-observations" label="字段诊断结果">
      <template #cell-field_id="{row}">
        <strong>{{row.field_id}}</strong>
        <div v-if="profile(row.field_id)"><RouterLink :to="profile(row.field_id)">查看当前画像</RouterLink></div>
      </template>
      <template #cell-dimension="{row}">{{names[row.dimension] || row.dimension}}</template>
      <template #cell-status="{row}">{{reasonText(row.status)}}</template>
      <template #cell-counts="{row}">{{countText(row.long_count)}} / {{countText(row.short_count)}}</template>
      <template #cell-updated_at="{row}">{{timeText(row.updated_at)}}</template>
      <template #cell-expires_at="{row}">{{row.expires_at ? timeText(row.expires_at) : '—'}}</template>
      <template #cell-reason="{row}">{{row.reason || '—'}}</template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
    <RouterLink to="/data/fields">查看账号本地字段画像</RouterLink>
  </StatePanel>
</template>
