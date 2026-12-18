<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElAlert, ElButton, ElOption } from 'element-plus'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { readTaskDetail, issueTaskAction } from '../../shared/api/research.js'
import { localTime } from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import SelectField from '../../shared/ui/SelectField.vue'
import TaskIdentity from './TaskIdentity.vue'
import TaskState from './TaskState.vue'

const props = defineProps({taskId:{type:String,required:true}})
const store = useWorkbenchStore()
const route = useRoute()
const progress = computed(() => route.name === 'task-detail')
const row = computed(() => {
  const snapshot = store.taskDetails[props.taskId]
  return snapshot?.task_id === props.taskId ? snapshot : null
})
const verified = ref(false)
const error = ref(''), message = ref(''), busy = ref(false), loading = ref(false)
const stale = computed(() => !verified.value || !!error.value)
const choices = computed(() => row.value?.recovery_choices || [])
const recoveryToken = ref('')
const completedStudy = computed(() => row.value?.task_kind==='prestudy' && row.value.status==='exited' &&
  row.value.outcome?.result_status==='FIELD_PRESTUDY_COMPLETE' && row.value.pending_simulations===0 &&
  row.value.contract_compatible===true)
const labels={attribute:'仅恢复归因',stop:'停止',recover:'恢复执行',resume:'继续研究',continue:'启用持续研究',delete:'删除本地证据',acknowledge:'确认旧进程已结束'}
const confirmations={
  attribute:'仅为已读回且归因待完成的批次恢复归因，可能调用原模型。不会发起回测或优化，未结算的调用保持隔离。确认？',
  stop:'向原任务发送停止信号；已发送的 Simulation 不会被撤销。确认？',
  recover:'按原任务和冻结证据恢复，不重发未知 Simulation。确认？',
  resume:'沿用原模型、范围和预算继续研究。确认？',
  continue:'在原 Campaign 上启用持续研究，保持原范围与预算约束。确认？',
  acknowledge:'确认旧 Agent 与 Driver 已退出，并已核对可能未完成的 Simulation？此操作不证明远端已结束。'
}

let timer, disposed = false, controller
async function refresh() {
  if (disposed || loading.value || busy.value) return
  loading.value = true
  controller = new AbortController()
  try {
    const data = await readTaskDetail(props.taskId,{signal:controller.signal})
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

function canAct(kind, token = null) {
  if (!progress.value || stale.value || busy.value || loading.value) return false
  if (!row.value?.action_launch_id || !row.value.action_revision) return false
  if (!['stop','delete'].includes(kind) && !store.credentials?.configured) return false
  if (kind === 'recover' && choices.value.length > 1) return choices.value.some(item=>item.token===token)
  return row.value.available_actions.includes(kind)
}

async function act(kind, token = null) {
  if (!canAct(kind,token)) return
  const {action_launch_id:launch_id, action_revision:revision, action_tokens} = row.value
  const actionToken = action_tokens?.[kind]
  if (kind==='recover' && choices.value.length===1) token=choices.value[0].token
  if (kind==='delete') {
    if (window.prompt('永久删除本地研究证据；不会撤销平台操作。输入完整 Task ID 确认：')!==props.taskId) return
  } else if (!window.confirm(confirmations[kind])) return
  busy.value = true
  message.value = ''
  try {
    const result = await issueTaskAction({
      action:kind, task_id:props.taskId, launch_id, revision,
      ...(token ? {recovery_token:token} : {}),
      ...(actionToken ? {action_token:actionToken} : {})
    })
    message.value = '服务端回执：'+(result.status||labels[kind])+'；请核对实际状态。'
    if (kind==='delete') store.forgetTaskDetail(props.taskId)
  } catch (e) {
    message.value = e.message+'。结果不确定时请先核对状态，禁止盲目重试。'
  } finally {
    busy.value = false
    await refresh()
  }
}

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
  <section class="panel task-banner" aria-label="任务状态">
    <div class="task-summary">
      <template v-if="row">
        <TaskIdentity :row="row"/>
        <TaskState :row="row"/>
        <span class="muted" :title="row.updated_at">更新于 {{ localTime(row.updated_at) }}</span>
      </template>
      <span v-else role="status">{{ loading ? '正在读取任务…' : '暂无可用的任务详情' }}</span>
      <div class="actions">
        <ElButton @click="refresh" :disabled="busy||loading">刷新任务</ElButton>
        <template v-if="progress && row">
          <ElButton v-for="kind in row.available_actions" :key="kind" plain
            :type="kind==='delete'?'danger':kind==='stop'?'warning':'default'"
            :disabled="!canAct(kind)" @click="act(kind)">{{ labels[kind]||kind }}</ElButton>
        </template>
      </div>
    </div>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="'读取失败，已有详情可能陈旧：' + error"/>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="row && stale" class="warn-text">当前显示上次读取的快照；重新核验前禁止操作。</p>
    <template v-if="row">
      <p v-if="row.pending_simulations!==0" class="warn-text">平台在途 {{row.pending_simulations??'未知'}}，请核对远端回执。</p>
      <p v-if="row.stop_requested" class="warn-text">停止请求不撤销已发送的回测。</p>
      <div v-if="row.model_preflight && (row.model_preflight.pending?.length ||
          row.model_preflight.attribution_pending || Object.keys(row.model_preflight.dataset_blocks || {}).length)"
          class="task-preflight" aria-label="恢复前检查" role="region">
        <p v-for="entry in row.model_preflight.pending" :key="entry.call_id" class="warn-text">
          <time v-if="entry.started_at" :datetime="entry.started_at">{{localTime(entry.started_at)}} · </time>
          {{ entry.dataset_id || '未确认 Dataset' }} · {{ entry.task==='attribute_results'?'回测归因':entry.task }}
          · {{entry.status==='UNKNOWN'?'结果未知':'模型调用未结算'}}
          · {{entry.response_present?'原响应待核验':'缺少原响应，禁止重发'}}
          <code>{{entry.call_id}}</code>
        </p>
        <p v-if="row.model_preflight.attribution_pending">
          已读回待归因 {{row.model_preflight.attribution_pending}} 批 · 可单独恢复 {{row.model_preflight.attribution_ready}} 批。
          <span v-if="row.model_preflight.attribution_ready">仅恢复归因将复用原回执，不重复回测。</span>
          <span v-else>需先核对原模型调用和回执，无需重复回测。</span>
        </p>
        <template v-for="(reason,dataset) in row.model_preflight.dataset_blocks" :key="dataset">
          <p v-if="!row.model_preflight.blocked?.[dataset]" class="warn-text">{{dataset}} · {{reason}}</p>
        </template>
      </div>
      <p v-if="row.action_notice && !completedStudy" class="warn-text">{{row.action_notice}}</p>
      <template v-if="progress">
        <p v-if="completedStudy">本次预研任务已完成。请在「字段诊断结果」核对每个字段的六维条件覆盖情况。</p>
        <p v-if="row.task_scope?.objective">目标 {{row.task_scope.objective}}</p>
        <div v-if="choices.length>1" class="actions">
          <SelectField label="选择已核验恢复证据" v-model="recoveryToken" clearable value-on-clear="" placeholder="请选择" filterable>
            <ElOption v-for="item in choices" :key="item.token" :value="item.token"
              :label="[item.label,item.run_id,item.status].filter(Boolean).join(' · ')" />
          </SelectField>
          <ElButton :disabled="!canAct('recover',recoveryToken)" @click="act('recover',recoveryToken)">恢复所选证据</ElButton>
        </div>
        <OnDemandDetails v-if="completedStudy && row.action_notice" label="恢复操作说明">
          <p>{{row.action_notice}}</p>
        </OnDemandDetails>
        <OnDemandDetails label="任务编号与原始状态">
          <p class="mono wrap">{{taskId}}</p>
          <p>{{row.workflow}} · {{row.status}} · {{row.outcome?.result_status||row.outcome?.status||'未知'}}</p>
        </OnDemandDetails>
      </template>
    </template>
  </section>
  <RouterView v-if="row && verified" :key="row.launch_id" :row="row"/>
</template>

<style scoped>
.task-banner{padding:15px 17px;display:grid;grid-template-columns:minmax(0,1fr);gap:8px}
.task-summary{display:flex;align-items:center;flex-wrap:wrap;gap:10px 22px}
.task-summary>.muted{margin-left:auto;font-size:13px}
.task-banner>p,.task-banner>.actions,.task-banner>details{margin:0;padding:0}
.task-banner>details{font-size:13px}
.task-banner>details p{overflow-wrap:anywhere}
@media(max-width:800px){
  .task-banner{padding:12px}
  .task-summary{gap:8px 14px}
  .task-summary>.muted{margin-left:0}
}
</style>

<style scoped>
.task-preflight { margin: 12px 0; padding: 10px 14px; border-left: 3px solid var(--teal); overflow-wrap: anywhere; }
.task-preflight p { margin: 4px 0; line-height: 1.65; }
.task-preflight code { white-space: normal; font-size: .9em; }
</style>
