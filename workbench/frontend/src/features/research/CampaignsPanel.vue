<script setup>
import { ElAlert, ElButton, ElTag } from 'element-plus'
import {scopeLabel,statusLabel} from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import { ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { readSummary, readCampaignDetail, readCampaignPage } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import ResearchFunnelPanel from './ResearchFunnelPanel.vue'
import {attributionLabel} from './research-evidence.js'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'

const props=defineProps({taskId:{type:String,default:''}})
const store=useWorkbenchStore()
const busy=ref(false),error=ref(''),summary=ref(null),summaryId=ref(''),summaryTaskId=ref('')
const summaryPageSize=ref(20),summaryLoading=ref(false)
const detailTarget=ref(null),detailView=ref('subtasks'),detailResult=ref(null),detailPageSize=ref(20),detailLoading=ref(false),detailError=ref('')
const {result:campaignPage,items:campaigns,error:queryError,loading:queryLoading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readCampaignPage({...args,taskId:props.taskId||undefined,owner:props.taskId?'all':'unassigned'}),{key:props.taskId?'':'unassigned-campaigns',interval:30000,canRefresh:()=>!busy.value})
watch(()=>store.refreshVersion,()=>{if(!queryLoading.value)refresh()})
function campaignId(row){return row.campaign_id||row.id||''}
function detail(row){return JSON.stringify({request:row.request,coverage:row.coverage,budget:row.budget,active_scope:row.active_scope,subtasks_count:row.subtasks_count,unresolved_count:row.unresolved_count,unselected_dataset_count:row.unselected_dataset_count},null,2)}
async function loadDetail(row=null,view=detailView.value,page=1){
  const previousTarget=detailTarget.value
  if(row)detailTarget.value=row
  const target=detailTarget.value
  if(!target||!campaignId(target)||['ownership_ambiguous','unreadable'].includes(target.status)||detailLoading.value)return
  if((row&&row!==previousTarget)||view!==detailView.value)detailResult.value=null
  detailView.value=view;detailLoading.value=true;detailError.value=''
  try{detailResult.value=await readCampaignDetail(campaignId(target),target.task_id,{view,page,pageSize:detailPageSize.value})}
  catch(e){detailError.value=e.message;detailResult.value=null}
  finally{detailLoading.value=false}
}
function changeDetailPage(page){loadDetail(null,detailView.value,page)}
function changeDetailPageSize(size){detailPageSize.value=size;loadDetail(null,detailView.value,1)}
async function loadSummaryPage(page=1){
  if(!summaryId.value||!summaryTaskId.value||summaryLoading.value)return
  summaryLoading.value=true;error.value=''
  try{summary.value=await readSummary(summaryId.value,summaryTaskId.value,{page,pageSize:summaryPageSize.value})}
  catch(e){error.value=e.message}
  finally{summaryLoading.value=false}
}
async function openSummary(row){
  if(busy.value||summaryLoading.value||!row||!campaignId(row)||!row.task_id)return
  summary.value=null;summaryId.value=campaignId(row);summaryTaskId.value=row.task_id
  await loadSummaryPage(1)
}
function changeSummaryPage(page){loadSummaryPage(page)}
function changeSummaryPageSize(size){summaryPageSize.value=size;loadSummaryPage(1)}
const viewLabels={subtasks:'数据集进度',combinations:'冻结组合',unresolved:'未解决项',unselected_datasets:'未选来源及原因',selected_datasets:'已选优化来源',reviews:'Dataset 复盘',batches:'批次与归因'}
const campaignColumns=[{"key":"c0","label":"研究范围","required":true,"class":"wrap"},{"key":"c1","label":"状态"},{"key":"c2","label":"批次完成 / 尝试"},{"key":"c3","label":"覆盖率"},{"key":"c4","label":"任务回测预算"},{"key":"c5","label":"操作","required":true}]
</script>
<template>
  <StatePanel :title="props.taskId?'Regular Campaign · 范围与预算':'未归属 Regular 历史证据'" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="busy||queryLoading" placeholder="Campaign / Task / 状态 / Region" sort-label="Campaign ID" @search="search" @order="order" @refresh="refresh" />
    <ElAlert v-if="queryError" type="error" :closable="false" show-icon :title="queryError" />
    <p v-else-if="queryLoading && !campaignPage" class="notice" role="status">正在读取 Campaign 页…</p>
    <p v-if="!props.taskId">仅显示未关联任务的 Campaign。</p>
    <p v-if="campaignPage && !campaigns.length" class="notice">当前查询没有匹配的 Regular Campaign 记录。</p>
    <DataTable stack-on-mobile v-if="campaigns.length" :columns="campaignColumns" :rows="campaigns" :row-key="row=>campaignId(row)+':'+(row.task_id||'')+':'+(row.path||'')" layout-key="campaigns" label="Campaign 管理">
      <template #cell-c0="{row}">{{ scopeLabel(row.request||row.active_scope||row) }}<div class="mono muted" :title="campaignId(row)">{{props.taskId?campaignId(row).slice(0,8):campaignId(row)}}</div></template>
      <template #cell-c1="{row}">{{ statusLabel(row.status) }} <ElTag v-if="row.contract_compatible===false" type="warning" round>旧契约不可续跑</ElTag></template>
      <template #cell-c2="{row}">{{ row.batches_completed??'未知' }} / {{ row.batches_attempted??'未知' }}</template>
      <template #cell-c3="{row}">{{ row.coverage?.completed_combinations??'未知' }} / {{ row.coverage?.eligible_combinations??'未知' }}</template>
      <template #cell-c4="{row}">{{ row.budget?.used?.simulations??'未知' }} / {{ row.budget?.limits?.simulations??'未设上限' }}</template>
      <template #cell-c5="{row}"><div class="actions">
          <ElButton v-if="row.has_summary&&row.task_id" :disabled="busy||summaryLoading" @click="openSummary(row)">查看复盘</ElButton>
          <RouterLink v-if="row.task_id&&!props.taskId" :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink>
        </div></template>
      <template #detail="{row}">
        <OnDemandDetails :label="'范围详情 · 数据集任务 ' + (row.subtasks_count??'未知') + ' · 未解决 ' + (row.unresolved_count??'未知')">
          <div class="actions">
            <ElButton v-for="(label,view) in viewLabels" :key="view"
              :disabled="detailLoading||['ownership_ambiguous','unreadable'].includes(row.status)"
              @click="loadDetail(row,view,1)">{{label}}</ElButton>
          </div>
          <OnDemandDetails :label="'原始范围与预算 · ' + campaignId(row)"><pre class="detail">{{ detail(row) }}</pre></OnDemandDetails>
        </OnDemandDetails>
      </template>
    </DataTable>
    <PaginationControls :result="campaignPage" :page-size="pageSize" :busy="busy||queryLoading" @page="go" @size="resize" />
    <section v-if="detailTarget" class="panel" aria-label="Campaign 分页详情">
      <div class="panel-head"><h3>{{ viewLabels[detailView] }} · {{ campaignId(detailTarget).slice(0,8) }}</h3><ElButton :disabled="detailLoading" @click="detailTarget=null;detailResult=null">关闭</ElButton></div>
      <ElAlert v-if="detailError" type="error" :closable="false" show-icon :title="detailError" />
      <p v-if="detailLoading" class="notice">正在读取 Campaign 详情页…</p>
      <div v-if="detailResult?.items?.length" class="cards">
        <article v-for="(item,index) in detailResult.items" :key="index" class="card">
          <h3>{{item.dataset_id||item.alpha_id||item.id||'记录 '+(index+1)}}</h3>
          <template v-if="item">
            <p v-if="item.alpha_id || item.selection?.alpha_id">Alpha {{item.alpha_id || item.selection.alpha_id}}</p>
            <p v-if="item.summary">{{item.summary}}</p>
            <p v-if="item.selection_reason">{{item.selection_reason}}</p>
            <p v-if="'attribution' in item">归因 {{attributionLabel(item.attribution)}}</p>
            <p v-if="item.branch">优化分支 {{item.child_status || item.branch}}</p>
            <p>{{statusLabel(item.status)}} · {{scopeLabel(item.scope||item)}}</p>
            <p v-if="item.reason||item.message">{{item.reason||item.message}}</p>
            <OnDemandDetails label="查看原始记录"><pre class="detail">{{JSON.stringify(item,null,2)}}</pre></OnDemandDetails>
          </template>
        </article>
      </div>
      <p v-else-if="detailResult" class="notice">当前详情视图没有匹配记录。</p>
      <PaginationControls :result="detailResult" :page-size="detailPageSize" :busy="detailLoading" :sizes="[10,20,50,100]" @page="changeDetailPage" @size="changeDetailPageSize" />
    </section>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="summaryLoading" class="notice">正在读取研究漏斗分页…</p>
    <ResearchFunnelPanel :summary="summary" :attempts-page-size="summaryPageSize" :attempts-busy="summaryLoading" @page="changeSummaryPage" @size="changeSummaryPageSize" />
    <OnDemandDetails v-if="summary" :label="'原始复盘记录 · '+summaryId.slice(0,8)"><pre class="detail">{{ JSON.stringify(summary,null,2) }}</pre></OnDemandDetails>
  </StatePanel>
</template>
