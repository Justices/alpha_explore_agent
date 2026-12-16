<script setup>
import {computed,ref} from 'vue'
import {useRoute} from 'vue-router'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {readSimulationPage} from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
const route=useRoute()
const taskId=typeof route.query.task_id==='string'?route.query.task_id:undefined
const {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readSimulationPage({...args,taskId}),{key:taskId?'':'simulation-results'})
const selection=ref([])
const eligibleKeys=computed(()=>items.value.filter(row=>row.evidence_status==='VERIFIED_LOCAL_READBACK').map(row=>row.id))
function toggle(row){
  if(row.evidence_status!=='VERIFIED_LOCAL_READBACK')return
  if(selection.value.includes(row.id))selection.value=selection.value.filter(id=>id!==row.id)
  else if(selection.value.length<4)selection.value=[...selection.value,row.id]
}
const columns=[{key:'compare',label:'对比'},{key:'identity',label:'Alpha / 回测批次',required:true},{key:'scope',label:'流程 / 范围'},{key:'status',label:'执行状态 / 证据'},{key:'metrics',label:'Sharpe / Fitness / Turnover'},{key:'owner',label:'任务归属'},{key:'updated_at',label:'更新时间'}]
</script>
<template>
  <StatePanel title="本地 Simulation 成果" :empty="false">
    <p class="notice">一条记录对应一次 Intent 或该 Intent 的一个已核验 Alpha。重复 Alpha ID 不合并不同回测证据。此列表不代表平台账号完整历史，也不计算 Candidate 或 Preferred；字段诊断排除在外。</p>
    <div class="actions"><RouterLink to="/candidates">候选 Alpha</RouterLink><RouterLink to="/results/preferred">优选 Alpha</RouterLink><RouterLink to="/compare">指标对比</RouterLink><RouterLink to="/audit">审核历史</RouterLink><RouterLink v-if="taskId" to="/results/simulations">返回全部回测</RouterLink></div>
    <div v-if="selection.length" class="actions"><RouterLink :to="{name:'compare',query:{simulation:selection}}">对比所选 {{selection.length}}/4</RouterLink></div>
    <p v-if="result?.excluded_mock_roots" class="notice">已排除 {{result.excluded_mock_roots}} 个离线模拟工作区。</p>
    <FilterBar v-model:query="query" :direction="direction" :busy="loading" placeholder="Alpha / Task / Batch / 状态" sort-label="更新时间" @search="search" @order="order" @refresh="refresh"/>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <p v-if="result&&!result.scan_complete" class="notice warn-text">本地证据扫描不完整，无法读取的路径或记录 {{result.unreadable_count}} 项；当前总数仅为已读取记录。</p>
    <p v-if="result&&result.total===0">未发现匹配的本地 Intent 证据。</p>
    <BulkSelection :keys="eligibleKeys" :selected="selection" :limit="4" :busy="loading" @select-page="selection=mergeSelection(selection,eligibleKeys,4)||selection" @deselect-page="selection=removeSelectionKeys(selection,eligibleKeys)" @clear="selection=[]"/>
    <DataTable :columns="columns" :rows="items" row-key="id" layout-key="simulation-results" label="回测成果">
      <template #cell-compare="{row}"><input v-if="row.evidence_status==='VERIFIED_LOCAL_READBACK'" type="checkbox" :checked="selection.includes(row.id)" :disabled="selection.length>=4&&!selection.includes(row.id)" aria-label="选择回测证据对比" @change="toggle(row)"/></template>
      <template #cell-identity="{row}">{{row.alpha_id||'尚无核验 Alpha'}}<div class="mono muted">{{row.batch_id}}</div></template>
      <template #cell-scope="{row}">{{row.workflow}} · {{row.region||'未知'}} / {{row.delay??'未知'}} / {{row.universe||'未知'}}</template>
      <template #cell-status="{row}">{{row.status}} · {{row.evidence_status}}</template>
      <template #cell-metrics="{row}">{{row.metrics.sharpe??'—'}} / {{row.metrics.fitness??'—'}} / {{row.metrics.turnover??'—'}}</template>
      <template #cell-owner="{row}"><RouterLink v-if="row.task_id" :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink><span v-else>{{row.owner_status}}</span></template>
    </DataTable>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize"/>
  </StatePanel>
</template>
