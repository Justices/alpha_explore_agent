<script setup>
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import TaskTelemetry from './TaskTelemetry.vue'
import ResearchFunnelPanel from './ResearchFunnelPanel.vue'
import {researchEvidenceRows} from './research-evidence.js'
import {readTaskDetail,readTaskEvidence,readTaskEvents,readSummary,readCampaignDetail,issueTaskAction} from '../../shared/api/research.js'
import './research.css'
const props=defineProps({taskId:{type:String,required:true}})
const store=useWorkbenchStore()
const row=ref(null),tab=ref('progress'),error=ref(''),message=ref(''),busy=ref(false),loading=ref(false)
const evidence=ref(null),events=ref(null),tabError=ref(''),tabBusy=ref(false),summary=ref(null)
const campaignPage=ref(null),campaignView=ref('subtasks'),campaignSize=ref(20),summarySize=ref(20)
let timer,disposed=false,controller=null,tabController=null,tabGeneration=0,summaryGeneration=0,campaignGeneration=0
const labels={stop:'停止',recover:'恢复执行',resume:'继续研究',continue:'启用持续研究',delete:'删除本地证据',acknowledge:'确认旧进程已结束'}
const confirmations={
  stop:'向原任务发送停止信号；已发送的 Simulation 不会被撤销。确认？',
  recover:'按原任务和冻结证据恢复，不重发未知 Simulation。确认？',
  resume:'沿用原模型、范围和预算继续研究。确认？',
  continue:'在原 Campaign 上启用持续研究，保持原范围与预算约束。确认？',
  acknowledge:'确认旧 Agent 与 Driver 已退出，并已核对可能未完成的 Simulation？此操作不证明远端已结束。'
}
const campaigns=computed(()=>evidence.value?.campaigns||[])
const native=computed(()=>researchEvidenceRows(evidence.value))
const show=value=>value==null||value===''?'未知':typeof value==='object'?JSON.stringify(value):String(value)
async function refresh(){
  if(disposed||loading.value||busy.value)return
  loading.value=true;controller=new AbortController()
  try{row.value=await readTaskDetail(props.taskId,{signal:controller.signal});error.value=''}
  catch(e){if(e.name!=='AbortError')error.value=e.message}
  finally{loading.value=false}
}
async function loadTab(next=tab.value){
  tab.value=next;const generation=++tabGeneration
  tabController?.abort();tabController=new AbortController()
  const signal=tabController.signal
  tabError.value='';tabBusy.value=true
  try{
    if(next==='events'){const data=await readTaskEvents(props.taskId,{signal});if(generation===tabGeneration)events.value=data}
    if(next==='results'){
      const data=await readTaskEvidence(props.taskId,{signal})
      if(generation===tabGeneration){evidence.value=data;campaignPage.value=null;summary.value=null}
      if(generation===tabGeneration&&row.value?.summary_campaign_id)await loadSummary(1)
    }
  }catch(e){if(generation===tabGeneration&&e.name!=='AbortError')tabError.value=e.message}
  finally{if(generation===tabGeneration)tabBusy.value=false}
}
async function loadSummary(page=1){
  const id=row.value?.summary_campaign_id,generation=tabGeneration,request=++summaryGeneration
  if(!id)return
  try{const data=await readSummary(id,props.taskId,{page,pageSize:summarySize.value,signal:tabController?.signal});if(generation===tabGeneration&&request===summaryGeneration)summary.value=data}
  catch(e){if(generation===tabGeneration&&request===summaryGeneration&&e.name!=='AbortError')tabError.value=e.message}
}
const selectedCampaign=ref('')
async function loadCampaign(id,view='subtasks',page=1){
  selectedCampaign.value=id;campaignView.value=view
  const generation=tabGeneration,request=++campaignGeneration
  try{const data=await readCampaignDetail(id,props.taskId,{view,page,pageSize:campaignSize.value,signal:tabController?.signal});if(generation===tabGeneration&&request===campaignGeneration)campaignPage.value=data}
  catch(e){if(generation===tabGeneration&&request===campaignGeneration&&e.name!=='AbortError')tabError.value=e.message}
}
const recoveryToken=ref('')
const choices=computed(()=>row.value?.recovery_choices||[])
async function act(kind,token=null){
  if(busy.value||loading.value||error.value||(!row.value?.available_actions?.includes(kind)&&!(kind==='recover'&&choices.value.some(item=>item.token===token))))return
  const launch=row.value.action_launch_id
  if(kind==='recover'&&choices.value.length===1&&!token)token=choices.value[0].token
  if(kind==='delete'){
    if(window.prompt('永久删除本地研究证据；不会撤销平台操作。输入完整 Task ID 确认：')!==props.taskId)return
  }else if(!window.confirm(confirmations[kind]))return
  busy.value=true;message.value=''
  try{const result=await issueTaskAction({action:kind,task_id:props.taskId,launch_id:launch,...(token?{recovery_token:token}:{})});message.value='服务端回执：'+(result.status||labels[kind])+'；请核对实际状态。';if(kind==='delete')row.value=null}
  catch(e){message.value=e.message+'。结果不确定时请先核对状态，禁止盲目重试。'}
  finally{busy.value=false;await refresh()}
}
onMounted(async()=>{await refresh();if(!disposed)timer=setInterval(()=>{if(!document.hidden)refresh()},2500)})
onUnmounted(()=>{disposed=true;clearInterval(timer);controller?.abort();tabController?.abort();tabGeneration++})
</script>
<template>
  <div class="actions"><RouterLink to="/tasks">返回研究任务</RouterLink><button @click="refresh" :disabled="busy||loading">刷新任务</button></div>
  <StatePanel title="任务状态" :empty="false">
    <p v-if="error" class="notice error" role="alert">读取失败，已有详情可能陈旧：{{error}}</p>
    <p v-if="message" class="notice" role="status">{{message}}</p>
    <p v-if="loading&&!row">正在读取任务…</p>
    <template v-if="row">
      <h3>{{row.workflow}} · {{row.status}}</h3><p class="mono">{{taskId}}</p>
      <p>研究结果 {{show(row.outcome?.result_status||row.outcome?.status)}} · 在途回测 {{show(row.pending_simulations)}} · 更新时间 {{show(row.updated_at)}}</p>
      <p v-if="row.action_notice" class="notice">{{row.action_notice}}</p>
      <div v-if="choices.length>1" class="actions"><label>选择已核验恢复证据<select v-model="recoveryToken"><option value="">请选择</option><option v-for="item in choices" :key="item.token" :value="item.token">{{item.label}} · {{item.run_id||''}} · {{item.status}}</option></select></label><button :disabled="busy||loading||!!error||!store.credentials?.configured||!choices.some(item=>item.token===recoveryToken)" @click="act('recover',recoveryToken)">恢复所选证据</button></div>
      <div class="actions"><button v-for="kind in row.available_actions" :key="kind" :disabled="busy||loading||!!error||(!['stop','delete'].includes(kind)&&!store.credentials?.configured)" @click="act(kind)">{{labels[kind]||kind}}</button></div>
    </template>
  </StatePanel>
  <div v-if="row">
    <nav class="domain-tabs" aria-label="任务详情">
      <button v-for="[key,label] in [['progress','执行进度'],['results','研究成果与复盘'],['events','日志与事件'],['config','任务配置']]" :key="key" :aria-current="tab===key?'page':undefined" @click="loadTab(key)">{{label}}</button>
    </nav>
    <p v-if="tabError" class="notice error" role="alert">{{tabError}}</p><p v-if="tabBusy">正在读取证据…</p>
    <StatePanel v-if="tab==='progress'" title="执行进度" :empty="false">
      <p>槽位 {{show(row.reserved_slots)}} / {{show(row.slots)}} · 队列位置 {{show(row.queue_position)}} · 远端待核对 {{show(row.pending_simulations)}}</p>
      <div v-if="row.expression_queue" class="stats">
        <div v-for="[key,label] in [['published_expressions','已发布表达式'],['waiting','待执行组'],['submitted','已提交组'],['read_back','已读回组'],['qualification_pending','待资格组'],['unresolved','未决组']]" :key="key" class="stat"><span>{{label}}</span><strong>{{show(row.expression_queue[key])}}</strong></div>
      </div>
      <div v-for="(counts,workflow) in row.native_simulations||{}" :key="workflow"><h3>{{workflow}} 原生回测</h3><p>准备 {{show(counts.prepared)}} · 已提交 {{show(counts.submitted)}} · 已读回 {{show(counts.read_back)}} · 未决 {{show(counts.unresolved)}}</p></div>
      <TaskTelemetry :row="row"/>
      <details><summary>阶段观测及原始证据（非完整生命周期计数）</summary><pre class="detail">{{JSON.stringify({stages:row.pipeline_stages,metrics:row.pipeline_metrics,outcome:row.outcome,recovery:row.recovery,errors:row.errors},null,2)}}</pre></details>
    </StatePanel>
    <StatePanel v-else-if="tab==='results'" title="研究成果与复盘" :empty="false">
      <button @click="loadTab('results')" :disabled="tabBusy">刷新研究证据</button>
      <p v-if="!evidence&&!tabBusy">尚无可读取的研究证据。</p>
      <template v-for="campaign in campaigns" :key="campaign.campaign_id">
        <h3>Campaign {{campaign.campaign_id}}</h3>
        <p>{{show(campaign.status)}} · 批次 {{show(campaign.batches_completed)}} / {{show(campaign.batches_attempted)}} · 范围覆盖 {{show(campaign.coverage?.completed_combinations)}} / {{show(campaign.coverage?.eligible_combinations)}}</p>
        <div class="actions"><button v-for="[view,label] in [['subtasks','Dataset 子任务'],['unresolved','未解决项'],['selected_datasets','已选 Dataset'],['unselected_datasets','未选 Dataset']]" :key="view" @click="loadCampaign(campaign.campaign_id,view)">{{label}}</button></div>
      </template>
      <template v-if="campaignPage"><h3>{{selectedCampaign}} · {{campaignView}}</h3><div v-for="(item,index) in campaignPage.items" :key="index" class="card"><p>{{show(item.dataset_id||item.id||item.item_index)}} · {{show(item.status)}}</p><details><summary>证据详情</summary><pre class="detail">{{JSON.stringify(item,null,2)}}</pre></details></div><PaginationControls :result="campaignPage" :page-size="campaignSize" @page="loadCampaign(selectedCampaign,campaignView,$event)" @size="campaignSize=$event;loadCampaign(selectedCampaign,campaignView,1)"/></template>
      <ResearchFunnelPanel :summary="summary" :attempts-page-size="summarySize" @page="loadSummary" @size="summarySize=$event;loadSummary(1)"/>
      <div v-for="item in native" :key="item.key" class="card"><h3>{{item.kind}} · {{item.id}}</h3><p>{{item.status}} · 来源 {{item.sourceAlphaId}} · 候选 {{item.candidateAlphaId}} · {{item.scope}}</p><p>Sharpe {{item.sharpe}} · Fitness {{item.fitness}} · Turnover {{item.turnover}}</p><details><summary>来源与回执</summary><pre class="detail">{{JSON.stringify({details:item.details,refs:item.refs},null,2)}}</pre></details></div>
      <p v-if="evidence?.result_status">认知结果：{{evidence.result_status}} · 目录：{{show(evidence.catalog_status)}}</p>
      <details v-if="evidence"><summary>原始研究证据（有界状态预览）</summary><pre class="detail">{{JSON.stringify(evidence,null,2)}}</pre></details>
      <RouterLink :to="{name:'simulation-results',query:{task_id:taskId}}">查看本任务回测成果</RouterLink>
    </StatePanel>
    <StatePanel v-else-if="tab==='events'" title="本次启动事件" :empty="false">
      <button @click="loadTab('events')" :disabled="tabBusy">刷新事件</button>
      <p class="notice">近期事件窗口，不代表完整日志历史。</p>
      <p v-if="events&&!events.length">暂无事件。</p>
      <ol><li v-for="(event,index) in events||[]" :key="index">{{show(event.time||event.timestamp)}} · {{show(event.message||event.stage||event.event)}}</li></ol>
      <details v-if="events"><summary>原始事件</summary><pre class="detail">{{JSON.stringify(events,null,2)}}</pre></details>
    </StatePanel>
    <StatePanel v-else title="原始任务配置" :empty="false">
      <p>Lead {{show(row.models?.lead)}} · Executor {{show(row.models?.executor)}} · 配额 {{show(row.slots)}}</p>
      <p>Launch {{show(row.launch_id)}} · 当前执行契约 {{row.contract_compatible?'兼容':'不可恢复或未确认'}}</p>
      <details><summary>原始命令参数（只读）</summary><pre class="detail">{{JSON.stringify(row.args,null,2)}}</pre></details>
    </StatePanel>
  </div>
</template>
