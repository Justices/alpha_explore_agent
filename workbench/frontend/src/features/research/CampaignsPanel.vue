<script setup>
import { ElAlert, ElButton, ElInput, ElOption, ElTag } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import {scopeLabel,statusLabel} from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import { ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { issueResearchAction, readSummary, readCampaignDetail, listModels, readCampaignPage } from '../../shared/api/research.js'
import { makeAdoptResearchAction, makeDeleteResearchAction } from './requests.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import ResearchFunnelPanel from './ResearchFunnelPanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'

const props=defineProps({taskId:{type:String,default:''}})
const store=useWorkbenchStore()
const busy=ref(false),error=ref(''),message=ref(''),summary=ref(null),summaryId=ref(''),summaryTaskId=ref('')
const summaryPageSize=ref(20),summaryLoading=ref(false)
const detailTarget=ref(null),detailView=ref('subtasks'),detailResult=ref(null),detailPageSize=ref(20),detailLoading=ref(false),detailError=ref('')
const adoptTarget=ref(null),adoptModels=ref([]),adoptLead=ref(''),adoptExecutor=ref(''),adoptSlots=ref('8'),adoptLoading=ref(false)
const {result:campaignPage,items:campaigns,error:queryError,loading:queryLoading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(args=>readCampaignPage({...args,taskId:props.taskId||undefined,owner:props.taskId?'all':'unassigned'}),{key:props.taskId?'':'unassigned-campaigns',interval:30000,canRefresh:()=>!busy.value&&!adoptTarget.value})
watch(()=>store.refreshVersion,()=>{if(!queryLoading.value)refresh()})
const active=new Set(['queued','running','recovering','execution_unknown'])
function campaignId(row){return row.campaign_id||row.id||''}
function canAdopt(row){return !props.taskId&&row.resumable===true&&row.contract_compatible!==false&&!!campaignId(row)&&!row.task_id&&!active.has(row.status)&&!['unreadable','ownership_ambiguous'].includes(row.status)}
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
async function act(kind,row){
  if(props.taskId||busy.value||kind!=='delete'||!row||row.task_id||!campaignId(row)||active.has(row.status)||['unreadable','ownership_ambiguous'].includes(row.status))return
  if(window.prompt('永久删除未归属 Campaign 的本地证据。输入完整 Campaign ID 确认：')!==campaignId(row))return
  busy.value=true;error.value='';message.value=''
  try{const result=await issueResearchAction(makeDeleteResearchAction(row));message.value='服务端已返回：'+(result.status||kind);await store.refresh()}
  catch(e){error.value=e.message+'。请先回读状态。'}
  finally{busy.value=false}
}
async function openAdopt(row){
  if(busy.value||adoptLoading.value||!canAdopt(row)||!store.credentials?.configured)return
  adoptTarget.value=row;adoptModels.value=[];adoptLead.value='';adoptExecutor.value='';adoptSlots.value='8'
  adoptLoading.value=true;error.value=''
  try{
    adoptModels.value=await listModels()
    if(!adoptModels.value.length)throw new Error('模型注册中心没有可供接续使用的模型 / Agent')
    const ids=new Set(adoptModels.value.map(item=>item.id))
    if(ids.has(row.models?.lead))adoptLead.value=row.models.lead
    if(ids.has(row.models?.executor))adoptExecutor.value=row.models.executor
  }catch(e){error.value=e.message;adoptTarget.value=null}
  finally{adoptLoading.value=false}
}
async function submitAdopt(){
  const row=adoptTarget.value
  if(busy.value||!row||!canAdopt(row))return
  let request
  try{request=makeAdoptResearchAction(row,{lead:adoptLead.value,executor:adoptExecutor.value,simulationSlots:adoptSlots.value})}
  catch(e){error.value=e.message;return}
  if(!window.confirm('接续历史 Regular Campaign '+campaignId(row)+'？将通过服务端恢复协议接管已有证据，可能继续研究；未知 Simulation 不会被前端自动重发。'))return
  busy.value=true;error.value='';message.value=''
  try{
    const result=await issueResearchAction(request)
    message.value='历史 Campaign 接续请求已接受：'+(result.status||'已返回')+'；正在回读原始状态。'
    adoptTarget.value=null
    await store.refresh()
  }catch(e){error.value=e.message+'。若结果不确定，请先回读任务状态，不要重复接续。'}
  finally{busy.value=false}
}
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
const viewLabels={subtasks:'数据集进度',unresolved:'未解决项',unselected_datasets:'未选数据集',selected_datasets:'已选数据集'}
const campaignColumns=[{"key":"c0","label":"研究范围","required":true,"class":"wrap"},{"key":"c1","label":"状态"},{"key":"c2","label":"批次完成 / 尝试"},{"key":"c3","label":"覆盖率"},{"key":"c4","label":"预算"},{"key":"c5","label":"操作","required":true}]
</script>
<template>
  <StatePanel :title="props.taskId?'Regular Campaign · 范围与预算':'未归属 Regular 历史证据'" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="busy||queryLoading" placeholder="Campaign / Task / 状态 / Region" sort-label="Campaign ID" @search="search" @order="order" @refresh="refresh" />
    <ElAlert v-if="queryError" type="error" :closable="false" show-icon :title="queryError" />
    <p v-else-if="queryLoading && !campaignPage" class="notice" role="status">正在读取 Campaign 页…</p>
    <p v-if="!props.taskId">以下为未关联任务的历史研究。接续时需核对原始范围，删除本地记录不会撤销平台请求。</p>
    <p v-if="campaignPage && !campaigns.length" class="notice">当前查询没有匹配的 Regular Campaign 记录。</p>
    <DataTable stack-on-mobile v-if="campaigns.length" :columns="campaignColumns" :rows="campaigns" :row-key="row=>campaignId(row)+':'+(row.task_id||'')+':'+(row.path||'')" layout-key="campaigns" label="Campaign 管理">
      <template #cell-c0="{row}">{{ scopeLabel(row.request||row.active_scope||row) }}<div class="mono muted" :title="campaignId(row)">{{props.taskId?campaignId(row).slice(0,8):campaignId(row)}}</div></template>
      <template #cell-c1="{row}">{{ statusLabel(row.status) }} <ElTag v-if="row.contract_compatible===false" type="warning" round>旧契约不可续跑</ElTag></template>
      <template #cell-c2="{row}">{{ row.batches_completed??'未知' }} / {{ row.batches_attempted??'未知' }}</template>
      <template #cell-c3="{row}">{{ row.coverage?.completed_combinations??'未知' }} / {{ row.coverage?.eligible_combinations??'未知' }}</template>
      <template #cell-c4="{row}">{{ row.budget?.used?.batches??'未知' }} / {{ row.budget?.limits?.batches??'未设上限' }}</template>
      <template #cell-c5="{row}"><div class="actions">
          <ElButton v-if="row.has_summary&&row.task_id" :disabled="busy||summaryLoading" @click="openSummary(row)">查看复盘</ElButton>
          <RouterLink v-if="row.task_id&&!props.taskId" :to="{name:'task-detail',params:{taskId:row.task_id}}">查看任务</RouterLink>
          <ElButton v-if="canAdopt(row)" :disabled="busy||adoptLoading||!store.credentials?.configured" @click="openAdopt(row)">接续历史研究</ElButton>
          <ElButton type="danger" plain v-if="!props.taskId&&!row.task_id&&!active.has(row.status)&&!['unreadable','ownership_ambiguous'].includes(row.status)" :disabled="busy" @click="act('delete',row)">删除研究</ElButton>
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
          <template v-if="detailView==='subtasks'||detailView==='unresolved'">
            <p>{{statusLabel(item.status)}} · {{scopeLabel(item.scope||item)}}</p>
            <p v-if="item.reason||item.message">{{item.reason||item.message}}</p>
            <OnDemandDetails label="查看原始记录"><pre class="detail">{{JSON.stringify(item,null,2)}}</pre></OnDemandDetails>
          </template>
        </article>
      </div>
      <p v-else-if="detailResult" class="notice">当前详情视图没有匹配记录。</p>
      <PaginationControls :result="detailResult" :page-size="detailPageSize" :busy="detailLoading" :sizes="[10,20,50,100]" @page="changeDetailPage" @size="changeDetailPageSize" />
    </section>
    <section v-if="adoptTarget" class="panel" aria-label="历史 Campaign 接续设置">
      <h3>接续历史 Campaign · {{ campaignId(adoptTarget) }}</h3>
      <p class="notice">该记录没有原 Task ID。必须明确选择当前注册的 Lead / Executor 与槽位；后端仍会核验历史证据和恢复所有权。</p>
      <p v-if="adoptLoading" class="notice">正在读取模型注册中心…</p>
      <div class="form-grid">
        <SelectField label="接续 Lead" v-model="adoptLead"
          :disabled="adoptLoading||busy"
          clearable value-on-clear="" placeholder="请选择 Lead" filterable>
          <ElOption v-for="model in adoptModels" :key="model.id" :value="model.id" :label="model.id + ' · ' + (model.kind || '未知') + ' / ' + (model.provider || '未知')" />
        </SelectField>
        <SelectField label="接续 Executor" v-model="adoptExecutor"
          :disabled="adoptLoading||busy"
          clearable value-on-clear="" placeholder="请选择 Executor" filterable>
          <ElOption v-for="model in adoptModels" :key="model.id" :value="model.id" :label="model.id + ' · ' + (model.kind || '未知') + ' / ' + (model.provider || '未知')" />
        </SelectField>
        <label>回测槽位（1–8）<ElInput v-model.number="adoptSlots" type="number" min="1" max="8" step="1" :disabled="busy" /></label>
      </div>
      <div class="actions"><ElButton type="primary" :disabled="busy||adoptLoading||!adoptLead||!adoptExecutor" @click="submitAdopt">确认接续历史研究</ElButton><ElButton :disabled="busy" @click="adoptTarget=null">取消</ElButton></div>
    </section>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="summaryLoading" class="notice">正在读取研究漏斗分页…</p>
    <ResearchFunnelPanel :summary="summary" :attempts-page-size="summaryPageSize" :attempts-busy="summaryLoading" @page="changeSummaryPage" @size="changeSummaryPageSize" />
    <OnDemandDetails v-if="summary" :label="'原始复盘记录 · '+summaryId.slice(0,8)"><pre class="detail">{{ JSON.stringify(summary,null,2) }}</pre></OnDemandDetails>
  </StatePanel>
</template>
