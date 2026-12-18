<script setup>
import { ElAlert, ElButton, ElOption } from 'element-plus'
import SelectField from '../../shared/ui/SelectField.vue'
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import TaskIdentity from './TaskIdentity.vue'
import TaskState from './TaskState.vue'
import {localTime, statusLabel} from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import TaskTelemetry from './TaskTelemetry.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import PrestudyResultsPanel from './PrestudyResultsPanel.vue'
import {readTaskDetail,readTaskEvidence,readTaskEvents,issueTaskAction} from '../../shared/api/research.js'
import './research.css'
const props=defineProps({taskId:{type:String,required:true}})
const store=useWorkbenchStore()
const row=computed(()=>store.taskDetails[props.taskId]||null),fresh=ref(false),tab=ref('progress'),error=ref(''),message=ref(''),busy=ref(false),loading=ref(false)
const evidence=ref(null),events=ref(null),tabError=ref(''),tabBusy=ref(false)
const isCognition=computed(()=>row.value?.task_kind==='cognition')
const isAlpha=computed(()=>row.value?.task_kind==='alpha')
const isPrestudy=computed(()=>row.value?.task_kind==='prestudy')
const completedStudy=computed(()=>isPrestudy.value && row.value.status==='exited' &&
  row.value.outcome?.result_status==='FIELD_PRESTUDY_COMPLETE' && row.value.pending_simulations===0 &&
  row.value.contract_compatible===true)
const queueStats=computed(()=>[
  ['published_expressions',isPrestudy.value?'诊断表达式':'已发布表达式'],['published_groups','总组数'],
  ['waiting','待执行组'],['submitted','提交中或在途组'],['read_back','已读回组'],
  ...(!isPrestudy.value?[['qualification_pending','待资格组']]:[]),['unresolved','未决组'],
])
const detailTabs=computed(()=>[
  ['progress','执行进度'],['results',isPrestudy.value?'字段诊断结果':isAlpha.value?'研究成果与复盘':'任务结果'],
  ['events','日志与事件'],['config','任务配置']
])
const nativeTab=ref(false)
let timer,disposed=false,controller=null,tabController=null,tabGeneration=0
const labels={stop:'停止',recover:'恢复执行',resume:'继续研究',continue:'启用持续研究',delete:'删除本地证据',acknowledge:'确认旧进程已结束'}
const confirmations={
  stop:'向原任务发送停止信号；已发送的 Simulation 不会被撤销。确认？',
  recover:'按原任务和冻结证据恢复，不重发未知 Simulation。确认？',
  resume:'沿用原模型、范围和预算继续研究。确认？',
  continue:'在原 Campaign 上启用持续研究，保持原范围与预算约束。确认？',
  acknowledge:'确认旧 Agent 与 Driver 已退出，并已核对可能未完成的 Simulation？此操作不证明远端已结束。'
}
const show=value=>value==null||value===''?'未知':typeof value==='object'?JSON.stringify(value):String(value)
async function refresh(){
  if(disposed||loading.value||busy.value)return
  loading.value=true;controller=new AbortController()
  try{const data=await readTaskDetail(props.taskId,{signal:controller.signal});if(!disposed){if(data?.task_id!==props.taskId)throw new Error('任务身份不匹配');store.rememberTaskDetail(data);fresh.value=true;error.value=''}}
  catch(e){if(!disposed&&e.name!=='AbortError'){fresh.value=false;error.value=e.message}}
  finally{loading.value=false}
}
async function loadTab(next=tab.value){
  tab.value=next;const generation=++tabGeneration
  tabController?.abort();tabController=new AbortController()
  const signal=tabController.signal
  tabError.value='';tabBusy.value=true
  try{
    if(next==='events'){const data=await readTaskEvents(props.taskId,{signal});if(generation===tabGeneration)events.value=data}
    if(next==='results'&&isCognition.value){
      const data=await readTaskEvidence(props.taskId,{signal})
      if(generation===tabGeneration)evidence.value=data
    }
  }catch(e){if(generation===tabGeneration&&e.name!=='AbortError')tabError.value=e.message}
  finally{if(generation===tabGeneration)tabBusy.value=false}
}
const recoveryToken=ref('')
const choices=computed(()=>row.value?.recovery_choices||[])
async function act(kind,token=null){
  if(!fresh.value||busy.value||loading.value||error.value||(!row.value?.available_actions?.includes(kind)&&!(kind==='recover'&&choices.value.some(item=>item.token===token))))return
  const launch=row.value.action_launch_id, revision=row.value.action_revision, actionToken=row.value.action_tokens?.[kind]
  if(!launch||!revision)return
  if(kind==='recover'&&choices.value.length===1&&!token)token=choices.value[0].token
  if(kind==='delete'){
    if(window.prompt('永久删除本地研究证据；不会撤销平台操作。输入完整 Task ID 确认：')!==props.taskId)return
  }else if(!window.confirm(confirmations[kind]))return
  busy.value=true;fresh.value=false;message.value=''
  try{const result=await issueTaskAction({action:kind,task_id:props.taskId,launch_id:launch,revision,...(token?{recovery_token:token}:{}),...(actionToken?{action_token:actionToken}:{})});message.value='服务端回执：'+(result.status||labels[kind])+'；请核对实际状态。';if(kind==='delete'){store.forgetTaskDetail(props.taskId);fresh.value=false}}
  catch(e){message.value=e.message+'。结果不确定时请先核对状态，禁止盲目重试。'}
  finally{busy.value=false;await refresh()}
}
let lastPoll=0
onMounted(async()=>{await refresh();lastPoll=Date.now();if(!disposed)timer=setInterval(()=>{const active=['queued','running','recovering','execution_unknown'].includes(row.value?.status);if(!document.hidden&&(active||Date.now()-lastPoll>=30000)){lastPoll=Date.now();refresh()}},2500)})
onUnmounted(()=>{disposed=true;clearInterval(timer);controller?.abort();tabController?.abort();tabGeneration++})
</script>
<template>
  <StatePanel title="任务状态">
    <template #actions><ElButton @click="refresh" :disabled="busy||loading">刷新任务</ElButton></template>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="'读取失败，已有详情可能陈旧：' + error" />
    <p v-if="message" class="notice" role="status">{{message}}</p>
    <p v-if="loading&&!row">正在读取任务…</p><p v-if="row&&!fresh" class="notice">当前显示上次读取的快照；重新核验前禁止操作。</p>
    <template v-if="row">
      <div class="task-summary">
        <TaskIdentity :row="row"/>
        <TaskState :row="row"/>
        <span class="muted" :title="row.updated_at">更新于 {{ localTime(row.updated_at) }}</span>
      </div>
      <p v-if="completedStudy">本次预研任务已完成。请在「字段诊断结果」核对每个字段的六维条件覆盖情况。</p>
      <p v-if="row.task_scope?.objective" class="wrap">目标 {{row.task_scope.objective}}</p>
      <p v-if="row.pending_simulations!==0" class="warn-text">平台在途 {{row.pending_simulations??'未知'}}，请核对远端回执。</p>
      <p v-if="row.stop_requested" class="warn-text">停止请求不撤销已发送的回测。</p>
      <div v-if="row.action_notice" class="task-notice">
        <OnDemandDetails v-if="completedStudy" label="恢复操作说明"><p>{{row.action_notice}}</p>
        </OnDemandDetails>
        <p v-else class="notice warn-text">{{row.action_notice}}</p>
      </div>
      <OnDemandDetails label="任务编号与原始状态">
        <p class="mono wrap">{{taskId}}</p>
        <p>{{row.workflow}} · {{row.status}} · {{row.outcome?.result_status||row.outcome?.status||'未知'}}</p>
      </OnDemandDetails>
      <div v-if="choices.length>1" class="actions">
        <SelectField label="选择已核验恢复证据" v-model="recoveryToken" clearable value-on-clear="" placeholder="请选择" filterable>
          <ElOption v-for="item in choices" :key="item.token" :value="item.token"
            :label="[item.label,item.run_id,item.status].filter(Boolean).join(' · ')" />
        </SelectField>
        <ElButton :disabled="!fresh||busy||loading||!!error||!store.credentials?.configured||!choices.some(item=>item.token===recoveryToken)" @click="act('recover',recoveryToken)">恢复所选证据</ElButton>
      </div>
      <div v-if="row.available_actions.length" class="actions"><ElButton v-for="kind in row.available_actions" :type="kind==='delete'?'danger':kind==='stop'?'warning':'default'" plain :key="kind" :disabled="!fresh||busy||loading||!!error||(!['stop','delete'].includes(kind)&&!store.credentials?.configured)" @click="act(kind)">{{labels[kind]||kind}}</ElButton></div>
    </template>
  </StatePanel>
  <div v-if="row">
    <nav class="domain-tabs" aria-label="任务详情">
      <ElButton text v-for="[key,label] in detailTabs" :key="key" :aria-current="tab===key?'page':undefined" @click="loadTab(key)">{{label}}</ElButton>
    </nav>
    <ElAlert v-if="tabError" type="error" :closable="false" show-icon :title="tabError" /><p v-if="tabBusy">正在读取证据…</p>
    <StatePanel v-if="tab==='progress'" :title="isPrestudy?'诊断进度':'运行情况'">
      <p>已分配 {{show(row.reserved_slots)}} / {{show(row.slots)}} 个槽位<span v-if="row.status==='queued'"> · 队列位置 {{show(row.queue_position)}}</span></p>
      <div v-if="row.expression_queue" class="stats queue-stats">
        <div v-for="[key,label] in queueStats" :key="key" class="stat"><span>{{label}}</span><strong>{{show(row.expression_queue[key])}}</strong></div>
      </div>
      <div v-for="(counts,workflow) in row.native_simulations||{}" :key="workflow"><h3>{{workflow}} 原生回测</h3><p>准备 {{show(counts.prepared)}} · 已提交 {{show(counts.submitted)}} · 已读回 {{show(counts.read_back)}} · 未决 {{show(counts.unresolved)}}</p></div>
      <TaskTelemetry :row="row"/>
      <OnDemandDetails label="阶段观测及原始证据（非完整生命周期计数）"><pre class="detail">{{JSON.stringify({stages:row.pipeline_stages,metrics:row.pipeline_metrics,outcome:row.outcome,recovery:row.recovery,errors:row.errors},null,2)}}</pre></OnDemandDetails>
    </StatePanel>
    <PrestudyResultsPanel v-else-if="tab==='results'&&isPrestudy" :task-id="taskId"/>
    <StatePanel v-else-if="tab==='results'" :title="isAlpha?'本次研究':'任务结果'">
      <template v-if="isAlpha">
        <RouterLink :to="{name:'simulation-results',query:{task_id:taskId}}">查看本任务回测成果</RouterLink>
        <nav v-if="row.workflow==='regular'" class="domain-tabs" aria-label="研究证据类型"><ElButton text :aria-current="!nativeTab?'page':undefined" @click="nativeTab=false">Campaign 与复盘</ElButton><ElButton text :aria-current="nativeTab?'page':undefined" @click="nativeTab=true">原生优化分支</ElButton></nav>
        <CampaignsPanel v-if="row.workflow==='regular'&&!nativeTab" :task-id="taskId"/>
        <ResearchEvidencePanel v-else :task-id="taskId"/>
      </template>
      <template v-else>
        <ElButton v-if="isCognition" @click="loadTab('results')" :disabled="tabBusy">刷新研究证据</ElButton>
        <p v-if="isCognition&&!evidence&&!tabBusy">尚无可读取的认知证据。</p>
        <template v-if="!isCognition"><p>任务结果 {{statusLabel(row.outcome?.result_status||row.outcome?.status)}}</p><OnDemandDetails label="原始回执"><pre class="detail">{{JSON.stringify(row.outcome,null,2)}}</pre></OnDemandDetails></template>
        <p v-if="isCognition&&evidence">认知结果：{{show(evidence.result_status)}} · 目录：{{show(evidence.catalog_status)}}</p>
        <template v-if="isCognition&&evidence?.profile_plan">
          <p>数据画像 · {{evidence.profile_plan.mode}} · 已处理 {{evidence.profile_plan.processed}} / {{evidence.profile_plan.planned}} · {{evidence.profile_plan.state}}</p>
          <p>目标 {{evidence.profile_plan.targets_total}} · 规则样本 {{evidence.profile_plan.sample_count}} · 计划 {{evidence.profile_plan.plan_id}}</p>
          <p v-if="evidence.profile_plan.missing_partitions?.length">未读取 {{evidence.profile_plan.missing_partitions.join('、')}}</p>
          <template v-if="evidence.result">
            <p>{{evidence.result.status}} · 模型调用 {{evidence.result.model_calls}} 次 · 已报告 {{evidence.result.reported_tokens}} token · 用量不明 {{evidence.result.unknown_usage_attempts}} 次 · 预算 {{evidence.result.budget_status}}</p>
            <p>复用 {{evidence.result.reused}} · 换绑 {{evidence.result.rebound}} · 冲突 {{evidence.result.conflict}} · 不可用 {{evidence.result.unavailable}} · 失败 {{evidence.result.failed}} · 阻塞 {{evidence.result.blocked}} · 预算待处理 {{evidence.result.pending}}</p>
            <p v-if="evidence.result.semantic_total">语义评估 {{evidence.result.semantic_evaluated}} / {{evidence.result.semantic_total}} · 推断可用 {{evidence.result.semantic_usable}} / {{evidence.result.semantic_total}} · 未知 {{evidence.result.unknown}}</p>
          </template>
          <p v-if="evidence.result?.coverage">已归类 {{evidence.result.coverage.classified}} / {{evidence.result.coverage.total}} · 未分类 {{evidence.result.coverage.unclassified}} · 冲突 {{evidence.result.coverage.conflicting}}</p>
        </template>
        <RouterLink v-if="row.workflow==='data_cognition'" to="/data-intelligence">查看数据画像</RouterLink>
        <RouterLink v-else-if="row.workflow==='research_cognition'" to="/intelligence">查看研究知识</RouterLink>
        <OnDemandDetails v-if="evidence" label="原始研究证据"><pre class="detail">{{JSON.stringify(evidence,null,2)}}</pre></OnDemandDetails>
      </template>
    </StatePanel>
    <StatePanel v-else-if="tab==='events'" title="本次启动事件" :empty="false">
      <ElButton @click="loadTab('events')" :disabled="tabBusy">刷新事件</ElButton>
      <p class="notice">近期事件窗口，不代表完整日志历史。</p>
      <p v-if="events&&!events.length">暂无事件。</p>
      <ol><li v-for="(event,index) in events||[]" :key="index">{{localTime(event.time||event.timestamp)}} · {{show(event.message||event.stage||event.event)}}</li></ol>
      <OnDemandDetails v-if="events" label="原始事件"><pre class="detail">{{JSON.stringify(events,null,2)}}</pre></OnDemandDetails>
    </StatePanel>
    <StatePanel v-else title="执行设置">
      <p v-if="row.task_scope?.category">分类 {{row.task_scope.category}}</p>
      <p v-if="row.task_scope?.max_batches">每个数据集最多 {{row.task_scope.max_batches}} 批</p>
      <p>Lead {{show(row.models?.lead)}} · Executor {{show(row.models?.executor)}} · 配额 {{show(row.slots)}}</p>
      <p>当前执行契约 {{row.contract_compatible?'兼容':'不可恢复或未确认'}}</p>
      <OnDemandDetails label="启动编号与完整请求范围">
        <p class="mono wrap">{{show(row.launch_id)}}</p>
        <pre class="detail">{{JSON.stringify(row.task_scope,null,2)}}</pre>
      </OnDemandDetails>
      <OnDemandDetails label="原始命令参数（只读）"><pre class="detail">{{JSON.stringify(row.args,null,2)}}</pre></OnDemandDetails>
    </StatePanel>
  </div>
</template>
<style scoped>
.task-summary{margin:0 17px 14px;display:flex;align-items:center;gap:10px 26px;flex-wrap:wrap}
.task-summary>.muted{margin-left:auto;font-size:13px}
.queue-stats{grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:8px}
.queue-stats .stat{padding:10px 12px;border-radius:8px;background:var(--bg)}
.queue-stats strong{font-size:21px}
@media(max-width:600px){.task-summary>.muted{margin-left:0}}
</style>
