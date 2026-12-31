<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElDialog, ElInput, ElProgress } from 'element-plus'
import 'element-plus/es/components/progress/style/css'
import { EditPen, Refresh } from '@element-plus/icons-vue'
import { taskSections, taskSectionLabel } from '../../app/navigation.js'
import TaskPreflight from './TaskPreflight.vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { readTaskDetail, issueTaskAction, readTaskAction, readDisposition } from '../../shared/api/research.js'
import { rejectedSubmission } from '../../shared/api/http.js'
import { localTime, statusLabel } from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import CopyText from '../../shared/ui/CopyText.vue'
import StructuredDetail from '../../shared/ui/StructuredDetail.vue'
import { confirmAction, isConfirmOpen } from '../../shared/ui/confirm.js'
import TaskIdentity from './TaskIdentity.vue'
import TaskState from './TaskState.vue'
import TaskDeleteDialog from './TaskDeleteDialog.vue'

const props = defineProps({taskId:{type:String,required:true}})
const store = useWorkbenchStore()
const route = useRoute()
const router = useRouter()
const deletion = ref(null)
const renameTarget = ref(null), nameInput = ref(null), taskName = ref('')
const savingName = ref(false)
const progress = computed(() => route.name === 'task-detail')
const row = computed(() => {
  const snapshot = store.taskDetails[props.taskId]
  return snapshot?.task_id === props.taskId ? snapshot : null
})
const verified = ref(false)
const error = ref(''), message = ref(''), busy = ref(false), loading = ref(false)
const stale = computed(() => !verified.value || !!error.value)
const pendingSlot = store.pendingSlot('task.action.'+props.taskId)
const pendingAction = ref(pendingSlot.get())
const dispositionSlot=store.pendingSlot('task.disposition.'+props.taskId)
const pendingDisposition=ref(dispositionSlot.get())
const latestDisposition=ref(null)
const hasPendingBand=computed(()=>Boolean(
  error.value || message.value || pendingAction.value || pendingDisposition.value ||
  (latestDisposition.value && latestDisposition.value.status!=='DELETED') ||
  (row.value?.stop_reason && row.value.stop_reason!==row.value.research_stop?.reason_code) ||
  row.value?.dispositions?.length ||
  (progress.value && row.value?.recovery_actions?.length) ||
  row.value?.targets?.length
))
const goalPercent=computed(()=>{
  const target=row.value?.goal_criteria?.count
  const matched=row.value?.goal_progress?.matched_count
  if(!Number.isFinite(target)||target<=0||!Number.isFinite(matched)||matched<0)return null
  return Math.min(100,Math.floor(100*matched/target))
})
const dispositionOp=computed(()=>{
  try{return JSON.parse(pendingDisposition.value)?.operation_id}catch{return null}
})
const labels={batch:'恢复原批次',prestudy:'恢复原诊断批次',reconcile:'仅核对原请求',attribute:'仅恢复归因',stop:'停止',resume:'继续研究',continue:'启用持续研究',delete:'删除任务'}
const confirmations={
  reconcile:'仅查询和核对已有的回测请求，不新建回测、不补标签。确认？',
  batch:'仅处理原批次的读回、标签、审核和结批。确认？',
  prestudy:'仅核对原批次已有诊断并补齐获准的标签和结算。确认？',
  attribute:'仅为已读回且归因待完成的批次恢复归因，可能产生模型费用。不会发起回测或优化，未结算的调用保持隔离。确认？',
  stop:'向原任务发送停止信号；已发送的 Simulation 不会被撤销。确认？',
  resume:'沿用原范围和预算继续研究，可能产生模型费用或发起新回测。确认？',
  continue:'在原 Campaign 上启用持续研究，保持原范围与预算约束，可能产生模型费用或发起新回测。确认？'
}

function recoveryLabel(plan){
  const steps=plan.target.steps
  if(steps.length===1 && steps[0]==='tag')return '仅补指定成员标签'
  if(steps.length===1 && steps[0]==='review')return '仅补指定成员首审'
  if(steps.includes('attribution'))return '归因并结清原范围'
  if(steps.length===1 && steps[0]==='settle')return '仅结清原分支'
  return labels[plan.action]
}
function recoveryConfirmation(plan){
  const target=plan.target
  const members=target.groups.flatMap(group=>group.members.map(member=>member.alpha_id||('成员 '+member.member_no)))
  const steps={reconcile:'核对读回',tag:'补标签',review:'补首审',settle:'结算',attribution:'归因（可能产生模型费用）'}
  return {
    title: recoveryLabel(plan),
    message: '仅执行 ' + target.steps.map(step=>steps[step]).join('、') + '。不会新建回测。',
    details: [
      { label: '目标范围', value: target.parent_research_id ? '优化子研究' : '原研究' },
      { label: '原批次', value: target.batch_id, mono: true },
      { label: '规模', value: target.groups.length + ' 组，共 ' + members.length + ' 个成员' },
      { label: '成员', value: members.join('、'), mono: true }
    ],
    tone: target.steps.includes('attribution') ? 'warning' : 'primary',
    confirmText: '确认执行'
  }
}
let timer, disposed = false, controller
async function refresh() {
  if (disposed || loading.value || busy.value || deletion.value || renameTarget.value || isConfirmOpen()) return
  loading.value = true
  controller = new AbortController()
  try {
    const data = await readTaskDetail(props.taskId,{signal:controller.signal,overview:true})
    if (disposed) return
    store.rememberTaskDetail(data)
    verified.value = true
    error.value = ''
  } catch (e) {
    if (!disposed && e.name !== 'AbortError') error.value = e.message
  } finally {
    loading.value = false
  }
}

function canAct(kind, plan=null) {
  if (!progress.value || stale.value || busy.value || loading.value || deletion.value || renameTarget.value) return false
  if (!row.value?.action_launch_id || !row.value.action_revision) return false
  if (!['stop','delete','reconcile'].includes(kind) && !store.credentials?.configured) return false
  if ((pendingAction.value || pendingDisposition.value) && !['stop','reconcile'].includes(kind)) return false
  if (plan) return plan.action===kind && row.value.recovery_actions?.includes(plan)
  return row.value.available_actions.includes(kind)
}

async function act(kind, plan=null) {
  if (!canAct(kind,plan)) return
  const {action_launch_id:launch_id, action_revision:revision} = row.value
  if (kind === 'delete') {
    deletion.value = row.value
    message.value = ''
    return
  }
  const config=kind==='reconcile' && row.value.task_kind==='cognition'
    ? {title:'核对认知任务',message:'只读取认知任务和模型调用的现有记录，确认核对？',confirmText:'确认核对'}
    : plan ? recoveryConfirmation(plan) : {
        title:labels[kind]||'确认操作',
        message:confirmations[kind],
        tone:['stop','resume','continue','attribute'].includes(kind)?'warning':'primary',
        confirmText:'确认'+ (labels[kind]||'执行')
      }
  const ok=await confirmAction(config)
  if(!ok||disposed||row.value?.action_launch_id!==launch_id||row.value?.action_revision!==revision||!canAct(kind,plan))return
  busy.value = true
  message.value = ''
  try {
    const request={action:kind, task_id:props.taskId, launch_id, revision}
    if (!['stop','reconcile'].includes(kind)) {
      request.action_id=crypto.randomUUID().replaceAll('-','')
      request.target=plan?.target??null
      const original=JSON.stringify(request)
      pendingSlot.save(original)
      pendingAction.value=original
    }
    const result=await issueTaskAction(request)
    if(result?.task_id!==props.taskId)throw new Error('任务回执不匹配')
    if(request.action_id){
      if(result.accepted!==true || result.action_id!==request.action_id || !result.accepted_launch_id)
        throw new Error('续作回执待核对')
      clearAction()
    }
    if (kind==='stop') {
      if(result.launch_id!==launch_id || !result.stop_requested_at)throw new Error('停止回执待核对')
      message.value = '已提交停止请求，请核对任务状态。'+(result.status ? '（'+statusLabel(result.status)+'）' : '')
    } else {
      message.value = kind==='reconcile'
        ? (result.observation_status==='RESTRICTED'?'当前仅可读取本地证据，请核对账号状态与观察权限。':'核对已结束，请查看剩余待办。')
        : '服务端已受理'+(plan?recoveryLabel(plan):labels[kind])+'，请核对实际状态。'
    }
  } catch (e) {
    if(!['stop','reconcile'].includes(kind) && rejectedSubmission(e))clearAction()
    message.value = e.message+'。结果不确定时请先核对状态，禁止盲目重试。'
  } finally {
    busy.value = false
    await refresh()
  }
}

function clearAction(){
  pendingSlot.clear()
  pendingAction.value=null
}
async function lookupAction(){
  busy.value=true
  try{
    const saved=JSON.parse(pendingAction.value)
    const result=await readTaskAction(props.taskId,saved.action_id)
    if(!result.deleted && !result.accepted_launch_id)throw new Error('缺少续作启动回执')
    message.value=result.deleted?'原续作已受理，任务已删除。':'原续作已受理，代次为 '+result.generation+'。'
    clearAction()
  }catch(e){message.value=e.message+'。请保留原动作号，稍后核对。'}
  finally{busy.value=false;await refresh()}
}
async function inspectDisposition(operationId){
  const result=await readDisposition(props.taskId,operationId)
  if(disposed)return
  latestDisposition.value=result
  if(operationId===dispositionOp.value){
    dispositionSlot.clear()
    pendingDisposition.value=null
  }
  message.value=result.status==='DELETED'?'原任务已删除。':result.pending_settlement
    ?'处置已记录，批次仍待结算。':'处置回执已核实。'
}
async function lookupDisposition(operationId,settle=false){
  if(busy.value||!operationId)return
  if(settle){
    if(stale.value || loading.value || latestDisposition.value?.operation_id!==operationId ||
      !latestDisposition.value.available_actions?.includes('settle_batch'))return
    const ok=await confirmAction({
      title:'仅结算原批次',
      message:'确认仅结算原处置对应的批次？不会重新放弃原组或启动回测。',
      details:[{label:'原处置号',value:operationId,mono:true}],
      tone:'warning',
      confirmText:'确认结算'
    })
    if(!ok||disposed||busy.value||stale.value||loading.value||latestDisposition.value?.operation_id!==operationId)return
  }
  busy.value=true
  try{
    if(settle)await issueTaskAction({action:'settle_batch',task_id:props.taskId,operation_id:operationId})
    await inspectDisposition(operationId)
  }catch(e){message.value=e.message+'。请按原处置号核对 '+operationId}
  finally{busy.value=false;if(settle)await refresh()}
}
async function dispose(item,action){
  if(busy.value||loading.value||stale.value||pendingDisposition.value||pendingAction.value||
    !row.value?.targets?.includes(item)||!item.allowed_actions.includes(action))return
  const abandon=item.pending_disposition===true
  const launchId=row.value.action_launch_id,revision=row.value.action_revision
  const ok=await confirmAction({
    title:abandon?'放弃未发送的整组':'结清原诊断申领',
    message:abandon?'确认永久放弃未发送的整组？已扣预算不会退回。':'确认仅结清已有终结依据的原诊断申领？',
    details:[
      {label:'原批次',value:item.batch_id,mono:true},
      {label:'目标标识',value:item.unit_id||item.observation_id,mono:true}
    ],
    tone:abandon?'danger':'warning',
    confirmText:abandon?'确认永久放弃':'确认结清'
  })
  if(!ok||disposed||busy.value||loading.value||stale.value||row.value?.action_launch_id!==launchId||row.value?.action_revision!==revision)return
  const data={action,task_id:props.taskId,launch_id:launchId,revision,
    operation_id:crypto.randomUUID().replaceAll('-',''),reason:'user confirmed original group disposition',confirm_abandon:abandon}
  for(const key of ['research_id','batch_id','batch_revision','unit_id','unit_revision','group_sha','member_digest','observation_id'])
    data[key]=item[key]??null
  busy.value=true
  latestDisposition.value=null
  let sent=false,confirmed=false
  try{
    const original=JSON.stringify(data)
    dispositionSlot.save(original)
    pendingDisposition.value=original
    sent=true
    const result=await issueTaskAction(data)
    confirmed=true
    if(result.operation_id!==data.operation_id)throw new Error('处置回执不匹配')
    await inspectDisposition(data.operation_id)
  }catch(e){
    if(!sent){message.value='待办保存失败，未提交处置。'+e.message;return}
    if(!confirmed && rejectedSubmission(e)){
      dispositionSlot.clear()
      pendingDisposition.value=null
    }
    message.value=e.message+'。请核对原组状态，处置号 '+data.operation_id
  }finally{busy.value=false;await refresh()}
}

function editName() {
  if (!row.value?.can_rename || stale.value || busy.value || loading.value || deletion.value) return
  renameTarget.value=row.value
  taskName.value=row.value.task_name || ''
  message.value=''
}

async function saveName() {
  const current=renameTarget.value
  if (!current || !taskName.value.trim() || savingName.value) return
  savingName.value=true
  try {
    const result=await issueTaskAction({action:'rename',task_id:props.taskId,task_name:taskName.value.trim(),
      launch_id:current.action_launch_id,revision:current.action_revision})
    if (result.task_id!==props.taskId || result.launch_id!==current.action_launch_id ||
      result.task_name!==taskName.value.trim()) throw new Error('任务名称回执不匹配')
  } catch (e) {
    message.value=e.message
  } finally {
    savingName.value=false
    renameTarget.value=null
    verified.value=false
    await refresh()
  }
}

function deletionFailed(reason) {
  deletion.value = null
  message.value = reason
  verified.value = false
  refresh()
}

watch(()=>store.refreshVersion,refresh)
onMounted(async () => {
  await refresh()
  if (disposed) return
  let lastPoll = Date.now()
  timer = setInterval(() => {
    const active = ['queued','running','recovering','execution_unknown'].includes(row.value?.status)
    if (!document.hidden && (active || Date.now()-lastPoll>=30000)) {
      lastPoll = Date.now()
      refresh()
    }
  },2500)
})
onUnmounted(() => {
  disposed = true
  clearInterval(timer)
  controller?.abort()
})
</script>

<template>
  <TaskDeleteDialog v-if="deletion" :row="deletion" @cancel="deletion=null"
    @failed="deletionFailed" @deleted="router.replace({name:'tasks'})" />
  <ElDialog v-if="renameTarget" :model-value="true" append-to-body title="修改任务名称"
    width="min(420px, calc(100vw - 32px))" :close-on-click-modal="false"
    :close-on-press-escape="!savingName" :show-close="!savingName" @opened="nameInput?.focus()"
    @update:model-value="visible=>{if(!visible && !savingName)renameTarget=null}">
    <ElInput ref="nameInput" v-model="taskName" aria-label="任务名称" maxlength="80" show-word-limit
      placeholder="输入任务名称" :disabled="savingName" @keydown.enter.prevent="saveName"/>
    <template #footer>
      <div class="name-actions">
        <ElButton :disabled="savingName" @click="renameTarget=null">取消</ElButton>
        <ElButton type="primary" :disabled="!taskName.trim()" :loading="savingName" @click="saveName">保存名称</ElButton>
      </div>
    </template>
  </ElDialog>
  <section class="panel task-banner" aria-label="任务状态">
    <div class="task-summary">
      <template v-if="row">
        <TaskIdentity class="task-title" :row="row">
          <ElButton v-if="progress && row.can_rename" :icon="EditPen" text circle
            title="修改任务名称" aria-label="修改任务名称" :disabled="busy||stale||loading" @click="editName"/>
        </TaskIdentity>
        <TaskState :row="row"/>
        <span class="muted" :title="row.updated_at">更新于 {{ localTime(row.updated_at) }}</span>
      </template>
      <span v-else role="status">{{ loading ? '正在读取任务…' : '暂无可用的任务详情' }}</span>
      <div class="actions">
        <ElButton :icon="Refresh" circle title="刷新任务" aria-label="刷新任务"
          @click="refresh" :disabled="busy||loading"/>
        <template v-if="progress && row">
          <ElButton v-for="kind in row.available_actions.filter(action => Object.hasOwn(labels,action)&&!['batch','prestudy'].includes(action))" :key="kind" plain
            :type="kind==='delete'?'danger':kind==='stop'?'warning':'default'"
            :disabled="!canAct(kind)" @click="act(kind)">{{ labels[kind]||kind }}</ElButton>
        </template>
      </div>
    </div>
    <nav v-if="row" class="task-view-nav" aria-label="任务视图切换">
      <RouterLink v-for="section in taskSections" :key="section.name"
        :to="{ name: section.name, params: { taskId: props.taskId } }">
        {{ taskSectionLabel(section, row.task_kind) }}
      </RouterLink>
    </nav>
    <TaskPreflight v-if="row" :row="row"/>
  </section>

  <section v-if="row && (row.goal_criteria || row.research_stop)" class="panel task-goal-band" aria-label="目标与停止">
    <div class="goal-head">
      <h2>目标与停止</h2>
      <span v-if="row.goal_criteria" role="status" class="muted">
        {{({met:'已达标',not_met:'未达标',pending:'证据待核'})[row.goal_progress?.status] || '进度待核'}}
        <span v-if="row.goal_progress?.as_of"> · {{localTime(row.goal_progress.as_of)}}</span>
      </span>
    </div>
    <template v-if="row.goal_criteria">
      <p>{{row.goal_criteria.qualification}} · 当前 {{row.goal_progress?.matched_count ?? '待核'}} / {{row.goal_criteria.count}} 个不同 Alpha
        <span v-if="row.goal_criteria.margin_gt_bp!=null"> · Margin &gt; {{row.goal_criteria.margin_gt_bp}} bp</span>
        · {{row.goal_criteria.include_optimizations?'含直属优化成果':'仅根研究'}}
      </p>
      <ElProgress v-if="goalPercent!=null" :percentage="goalPercent" :stroke-width="6" :show-text="false" color="var(--color-primary)" />
      <p v-if="row.goal_progress?.reason_code==='GOAL_SNAPSHOT_UNAVAILABLE'" class="warn-text">审核快照不可用，暂缓新增实验。</p>
    </template>
    <template v-if="row.research_stop">
      <p>{{localTime(row.research_stop.as_of)}} · {{row.research_stop.reason_code==='GOAL_REACHED'?'目标已达':'表达式预算已用尽'}}，已停止新增实验。
        <span v-if="row.goal_criteria">停止时符合 {{row.research_stop.matched_count}} 个。</span>
        已用 {{row.research_stop.charged}} 条，未覆盖组合 {{row.research_stop.unexamined.length}} 个，未启动的授权分支 {{row.research_stop.unstarted_branches.length}} 个。
      </p>
      <p v-if="row.obligation_refs?.length" class="warn-text">仍有未结工作，请核对下方恢复信息。</p>
    </template>
    <StructuredDetail
      :items="[
        {label:'进度状态',value:({met:'已达标',not_met:'未达标',pending:'证据待核'})[row.goal_progress?.status]||'进度待核'},
        {label:'已达标数',value:row.goal_progress?.matched_count},
        {label:'停止原因',value:row.research_stop?.reason_code==='GOAL_REACHED'?'目标已达':row.research_stop?.reason_code==='BUDGET_EXHAUSTED'?'表达式预算已用尽':row.research_stop?.reason_code},
        {label:'未覆盖组合数',value:row.research_stop?.unexamined?.length},
        {label:'未启动分支数',value:row.research_stop?.unstarted_branches?.length},
        {label:'未结工作项',value:row.obligation_refs?.length}
      ]"
      :raw="{当前进度:row.goal_progress,停止决定:row.research_stop,未结工作:row.obligation_refs}"
      raw-label="审核依据与未覆盖清单（原始 JSON）"
    />
  </section>

  <section v-if="hasPendingBand" class="panel task-alert-band" aria-label="提醒与待处理操作">
    <ElAlert v-if="error" type="error" :closable="false" show-icon
      :title="(row ? '读取失败，显示上次读取的快照，操作已禁用。' : '读取失败。') + error"/>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <div v-if="pendingAction || pendingDisposition" class="pending-actions-row">
      <ElButton v-if="pendingAction" :disabled="busy" @click="lookupAction">核对续作回执</ElButton>
      <ElButton v-if="pendingDisposition" :disabled="busy||!dispositionOp" @click="lookupDisposition(dispositionOp)">核对处置回执</ElButton>
    </div>
    <section v-if="latestDisposition && latestDisposition.status!=='DELETED'" class="pending-item" aria-label="处置回执">
      <p>原决定 {{latestDisposition.status}} · 当前批次 {{latestDisposition.current_batch.batch_status||'待核对'}}</p>
      <p v-if="latestDisposition.pending_settlement" class="warn-text">
        待结算 · {{latestDisposition.current_batch.reason||latestDisposition.pending_settlement}}
      </p>
      <ElButton v-if="latestDisposition.available_actions.includes('settle_batch')" :disabled="busy||loading||stale"
        @click="lookupDisposition(latestDisposition.operation_id,true)">仅结算原批次</ElButton>
      <StructuredDetail
        :items="[
          {label:'处置号',value:latestDisposition.operation_id,mono:true},
          {label:'原决定状态',value:statusLabel(latestDisposition.status)},
          {label:'当前批次状态',value:latestDisposition.current_batch?.batch_status?statusLabel(latestDisposition.current_batch.batch_status):'待核对'},
          {label:'待结算原因',value:latestDisposition.current_batch?.reason||latestDisposition.pending_settlement||'',tone:'warning'}
        ]"
        :raw="latestDisposition"
        raw-label="查看处置依据（原始 JSON）"
      />
    </section>
    <template v-if="row">
      <p v-if="row.stop_reason && row.stop_reason!==row.research_stop?.reason_code" class="warn-text">停止原因 · {{row.stop_reason==='user requested stop'?'用户请求停止':row.stop_reason}}</p>
      <OnDemandDetails v-if="row.dispositions?.length" label="原组处置记录">
        <div v-for="item in row.dispositions" :key="item.operation_id" class="pending-item">
          <span>批次 {{item.batch_id}} · {{item.batch_status}}</span>
          <ElButton :disabled="busy" @click="lookupDisposition(item.operation_id)">核对处置回执</ElButton>
        </div>
      </OnDemandDetails>
      <section v-if="progress && row.recovery_actions?.length" aria-label="定向收尾">
        <div v-for="(plan,index) in row.recovery_actions" :key="index" class="pending-item">
          {{plan.target.parent_research_id?'优化子研究':'原研究'}} ·
          {{plan.target.groups[0]?.members[0]?.alpha_id||plan.target.batch_id}}
          <ElButton :disabled="!canAct(plan.action,plan)"
            @click="act(plan.action,plan)">{{recoveryLabel(plan)}}</ElButton>
          <OnDemandDetails label="查看获准步骤和成员"><pre class="detail">{{JSON.stringify(plan.target,null,2)}}</pre></OnDemandDetails>
        </div>
      </section>
      <section v-if="row.targets?.length" aria-label="原请求待办">
        <p>待处置 {{row.pending_dispositions}} 组 · 待读回 {{row.pending_readbacks}} 组 · 待标签 {{row.pending_tags}} 个 · 待审核 {{row.pending_reviews}} 个</p>
        <div v-for="item in row.targets" :key="item.unit_id||item.observation_id" class="pending-item">
          {{item.parent_research_id?'优化子研究':'原研究'}} · {{statusLabel(item.status)}} {{item.blocked_reason||''}}
          <p v-for="conflict in item.transport_conflicts" :key="conflict.conflict_id" class="warn-text">
            传输证据冲突，核对号 <CopyText :value="conflict.conflict_id" label="复制核对号" /> · 原代次 {{conflict.launch_id}} · 原尝试 {{conflict.attempt_id}}。核清前禁止重发。
          </p>
          <template v-if="!item.transport_conflicts?.length">
            <p v-for="conflict in item.transport_conflict_ids" :key="conflict" class="warn-text">传输证据冲突，核对号 <CopyText :value="conflict" label="复制核对号" /></p>
          </template>
          <ElButton v-for="a in item.allowed_actions.filter(v=>['abandon_group','settle_probe'].includes(v))"
            :key="a" :disabled="busy||loading||stale||!!pendingAction||!!pendingDisposition" @click="dispose(item,a)">{{item.pending_disposition?'放弃未发送组':'结清原诊断'}}</ElButton>
          <OnDemandDetails label="核对原组和成员"><pre class="detail">{{JSON.stringify(item,null,2)}}</pre></OnDemandDetails>
        </div>
      </section>
    </template>
  </section>
  <RouterView v-if="row && verified" :key="row.launch_id" :row="row"/>
</template>

<style scoped>
.task-banner{padding:16px 18px 0;display:grid;grid-template-columns:minmax(0,1fr);gap:12px}
.task-summary{display:flex;align-items:center;flex-wrap:wrap;gap:10px 20px}
.task-title{max-width:100%}
.task-title :deep(.el-button){width:24px;height:24px;padding:0;flex:none}
.task-title :deep(strong){font-size:17px}
.task-summary>.muted{margin-left:auto;font-size:12px}
.task-view-nav{display:flex;flex-wrap:wrap;gap:4px;border-top:1px solid var(--border-subtle);margin:0 -18px;padding:0 12px}
.task-view-nav a{padding:10px 14px;font-size:13px;font-weight:500;color:var(--text-secondary);text-decoration:none;border-bottom:2px solid transparent}
.task-view-nav a:hover{color:var(--text-primary)}
.task-view-nav a[aria-current=page]{color:var(--color-primary);border-bottom-color:var(--color-primary);font-weight:650}
.task-goal-band,.task-alert-band{padding:14px 18px;display:grid;gap:10px}
.task-alert-band{border-color:var(--color-warning-soft-2);background:color-mix(in srgb,var(--color-warning-soft) 24%,var(--bg-surface))}
.goal-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.pending-actions-row{display:flex;flex-wrap:wrap;gap:8px}
.pending-item{overflow-wrap:anywhere;padding:8px 0;border-top:1px solid var(--border-subtle)}
.pending-item:first-child{border-top:0;padding-top:0}
.task-banner .actions,.name-actions{display:flex;flex-wrap:wrap;gap:8px;padding:0}
.name-actions{justify-content:flex-end}
.task-goal-band>p,.task-alert-band>p,.task-alert-band>details,.task-banner>p{margin:0;padding:0;font-size:13px;overflow-wrap:anywhere}
@media(max-width:800px){
  .task-banner{padding:12px 12px 0}
  .task-view-nav{margin:0 -12px;padding:0 6px}
  .task-view-nav a{padding:8px 10px}
  .task-goal-band,.task-alert-band{padding:12px}
  .task-summary{gap:8px 14px}
  .task-summary>.muted{display:none}
  .task-title{width:100%}
}
</style>
