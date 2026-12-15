<script setup>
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

const store=useWorkbenchStore()
const busy=ref(false),error=ref(''),message=ref(''),summary=ref(null),summaryId=ref(''),summaryTaskId=ref('')
const summaryPageSize=ref(20),summaryLoading=ref(false)
const detailTarget=ref(null),detailView=ref('subtasks'),detailResult=ref(null),detailPageSize=ref(20),detailLoading=ref(false),detailError=ref('')
const adoptTarget=ref(null),adoptModels=ref([]),adoptLead=ref(''),adoptExecutor=ref(''),adoptSlots=ref('8'),adoptLoading=ref(false)
const {result:campaignPage,items:campaigns,error:queryError,loading:queryLoading,query,pageSize,direction,go,search,resize,order,refresh}=usePagedQuery(readCampaignPage,{key:'campaigns',interval:30000,canRefresh:()=>!busy.value&&!adoptTarget.value})
watch(()=>store.refreshVersion,()=>{if(!queryLoading.value)refresh()})
const active=new Set(['queued','running','recovering','execution_unknown'])
function campaignId(row){return row.campaign_id||row.id||''}
function modelSnapshot(row){return row.models||{}}
function canResume(row){const m=modelSnapshot(row);return row.resumable===true&&row.contract_compatible!==false&&!!row.task_id&&!!campaignId(row)&&!!m.lead&&!!m.executor}
function canContinue(row){const m=modelSnapshot(row);return row.can_enable_continuation===true&&row.contract_compatible!==false&&!!row.task_id&&!!campaignId(row)&&!!m.lead&&!!m.executor}
function canAdopt(row){return row.resumable===true&&row.contract_compatible!==false&&!!campaignId(row)&&!row.task_id&&!active.has(row.status)&&!['unreadable','ownership_ambiguous'].includes(row.status)}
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
  if(busy.value||!row||!campaignId(row))return
  if(kind!=='delete'&&!row.task_id)return
  const models=modelSnapshot(row)
  if(['resume','continue'].includes(kind)&&(!models.lead||!models.executor)){error.value='缺少原任务 Lead / Executor 模型快照，禁止猜测模型续跑';return}
  if(kind==='resume'&&!canResume(row))return
  if(kind==='continue'&&!canContinue(row))return
  if(kind==='delete'&&(active.has(row.status)||['unreadable','ownership_ambiguous'].includes(row.status)))return
  if(kind==='resume'&&!window.confirm('恢复原 Regular Campaign？沿用 Lead='+models.lead+'、Executor='+models.executor+'；未知 Simulation 不会自动重发。'))return
  if(kind==='continue'&&!window.confirm('在原 Regular Campaign 上启用持续研究？沿用原模型、范围和预算约束。'))return
  if(kind==='delete'&&window.prompt('永久删除该 Campaign 的本地日志、结果和恢复文件。输入完整 Campaign ID 确认：')!==campaignId(row))return
  const request=kind==='delete'
    ?makeDeleteResearchAction(row)
    :{action:'resume',id:campaignId(row),task_id:row.task_id,lead:models.lead,executor:models.executor,...(kind==='continue'?{continuous:true}:{})}
  busy.value=true;error.value='';message.value=''
  try{
    const result=await issueResearchAction(request)
    message.value='服务端已返回：'+(result.status||kind)+'；正在回读原任务状态。'
    await store.refresh()
  }catch(e){error.value=e.message+'。若结果不确定，请先回读任务状态，避免重复执行。'}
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
const campaignColumns=[{"key":"c0","label":"Campaign","required":true,"class":"mono"},{"key":"c1","label":"状态"},{"key":"c2","label":"批次完成 / 尝试"},{"key":"c3","label":"覆盖率"},{"key":"c4","label":"预算"},{"key":"c5","label":"操作","required":true}]
</script>
<template>
  <StatePanel title="Regular Campaign 管理 · 范围、预算与续跑" :empty="false">
    <FilterBar v-model:query="query" :direction="direction" :busy="busy||queryLoading" placeholder="Campaign / Task / 状态 / Region" sort-label="Campaign ID" @search="search" @order="order" @refresh="refresh" />
    <p v-if="queryError" class="notice error" role="alert">{{ queryError }}</p>
    <p v-else-if="queryLoading && !campaignPage" class="notice" role="status">正在读取 Campaign 页…</p>
    <p class="notice">此处迁移旧版 Campaign 管理：显示用户硬约束、Dataset 子任务、覆盖率、预算与失败证据。恢复与持续研究沿用原任务模型快照；缺少快照时禁止猜测。删除只作用于本地研究证据，不会撤销已发送的平台请求。</p>
    <p v-if="campaignPage && !campaigns.length" class="notice">当前查询没有匹配的 Regular Campaign 记录。</p>
    <DataTable v-if="campaigns.length" :columns="campaignColumns" :rows="campaigns" :row-key="row=>campaignId(row)+':'+(row.task_id||'')+':'+(row.path||'')" layout-key="campaigns" label="Campaign 管理">
      <template #cell-c0="{row}">{{ campaignId(row) }}</template>
      <template #cell-c1="{row}">{{ row.status||'未知' }} <span v-if="row.contract_compatible===false" class="tag warn">旧契约不可续跑</span></template>
      <template #cell-c2="{row}">{{ row.batches_completed??'未知' }} / {{ row.batches_attempted??'未知' }}</template>
      <template #cell-c3="{row}">{{ row.coverage?.completed_combinations??'未知' }} / {{ row.coverage?.eligible_combinations??'未知' }}</template>
      <template #cell-c4="{row}">{{ row.budget?.used?.batches??'未知' }} / {{ row.budget?.limits?.batches??'未设上限' }}</template>
      <template #cell-c5="{row}"><div class="actions">
          <button v-if="row.has_summary" type="button" :disabled="busy||summaryLoading" @click="openSummary(row)">查看复盘</button>
          <button v-if="canResume(row)" type="button" :disabled="busy" @click="act('resume',row)">恢复研究</button>
          <button v-if="canAdopt(row)" type="button" :disabled="busy||adoptLoading||!store.credentials?.configured" @click="openAdopt(row)">接续历史研究</button>
          <button v-if="canContinue(row)" type="button" :disabled="busy" @click="act('continue',row)">启用持续研究</button>
          <button v-if="!active.has(row.status)&&!['unreadable','ownership_ambiguous'].includes(row.status)" type="button" :disabled="busy" @click="act('delete',row)">删除研究</button>
        </div></template>
      <template #detail="{row}">
        <details><summary>范围、预算与数量摘要 · {{ campaignId(row) }}</summary><pre class="detail">{{ detail(row) }}</pre></details>
        <div class="actions">
          <button type="button" :disabled="detailLoading||['ownership_ambiguous','unreadable'].includes(row.status)" @click="loadDetail(row,'subtasks',1)">Dataset 子任务页</button>
          <button type="button" :disabled="detailLoading||['ownership_ambiguous','unreadable'].includes(row.status)" @click="loadDetail(row,'unresolved',1)">未解决项页</button>
          <button type="button" :disabled="detailLoading||['ownership_ambiguous','unreadable'].includes(row.status)" @click="loadDetail(row,'unselected_datasets',1)">未选择 Dataset 页</button>
          <button type="button" :disabled="detailLoading||['ownership_ambiguous','unreadable'].includes(row.status)" @click="loadDetail(row,'selected_datasets',1)">已选 Dataset 页</button>
        </div>
      </template>
    </DataTable>
    <PaginationControls :result="campaignPage" :page-size="pageSize" :busy="busy||queryLoading" @page="go" @size="resize" />
    <section v-if="detailTarget" class="panel" aria-label="Campaign 分页详情">
      <div class="panel-head"><h3>Campaign 详情 · {{ campaignId(detailTarget) }} · {{ detailView }}</h3><button type="button" :disabled="detailLoading" @click="detailTarget=null;detailResult=null">关闭</button></div>
      <p v-if="detailError" class="notice error" role="alert">{{ detailError }}</p>
      <p v-if="detailLoading" class="notice">正在读取 Campaign 详情页…</p>
      <div v-if="detailResult?.items?.length" class="cards">
        <article v-for="(item,index) in detailResult.items" :key="item.dataset_id||item.id||item.item_index||index" class="card"><pre class="detail">{{ JSON.stringify(item,null,2) }}</pre></article>
      </div>
      <p v-else-if="detailResult" class="notice">当前详情视图没有匹配记录。</p>
      <PaginationControls :result="detailResult" :page-size="detailPageSize" :busy="detailLoading" :sizes="[10,20,50,100]" @page="changeDetailPage" @size="changeDetailPageSize" />
    </section>
    <section v-if="adoptTarget" class="panel" aria-label="历史 Campaign 接续设置">
      <h3>接续历史 Campaign · {{ campaignId(adoptTarget) }}</h3>
      <p class="notice">该记录没有原 Task ID。必须明确选择当前注册的 Lead / Executor 与槽位；后端仍会核验历史证据和恢复所有权。</p>
      <p v-if="adoptLoading" class="notice">正在读取模型注册中心…</p>
      <div class="form-grid">
        <label>接续 Lead
          <select v-model="adoptLead" :disabled="adoptLoading||busy"><option value="">请选择 Lead</option><option v-for="model in adoptModels" :key="model.id" :value="model.id">{{ model.id }} · {{ model.kind }} / {{ model.provider }}</option></select>
        </label>
        <label>接续 Executor
          <select v-model="adoptExecutor" :disabled="adoptLoading||busy"><option value="">请选择 Executor</option><option v-for="model in adoptModels" :key="model.id" :value="model.id">{{ model.id }} · {{ model.kind }} / {{ model.provider }}</option></select>
        </label>
        <label>回测槽位（1–8）<input v-model="adoptSlots" type="number" min="1" max="8" step="1" :disabled="busy" /></label>
      </div>
      <div class="actions"><button type="button" class="primary" :disabled="busy||adoptLoading||!adoptLead||!adoptExecutor" @click="submitAdopt">确认接续历史研究</button><button type="button" :disabled="busy" @click="adoptTarget=null">取消</button></div>
    </section>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="summaryLoading" class="notice">正在读取研究漏斗分页…</p>
    <ResearchFunnelPanel :summary="summary" :attempts-page-size="summaryPageSize" :attempts-busy="summaryLoading" @page="changeSummaryPage" @size="changeSummaryPageSize" />
    <details v-if="summary" open><summary>研究复盘 · {{ summaryId }}</summary><pre class="detail">{{ JSON.stringify(summary,null,2) }}</pre></details>
  </StatePanel>
</template>
