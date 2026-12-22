<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElDialog, ElInput, ElOption } from 'element-plus'
import { EditPen, Refresh } from '@element-plus/icons-vue'
import TaskPreflight from './TaskPreflight.vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { readTaskDetail, issueTaskAction } from '../../shared/api/research.js'
import { localTime } from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import SelectField from '../../shared/ui/SelectField.vue'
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
const recoveryCheck = computed(()=>{
  const data=row.value?.model_preflight
  return data && (data.global_error || data.pending?.length || data.attribution_pending ||
    Object.keys(data.dataset_blocks||{}).length) ? data : null
})
const choices = computed(() => row.value?.recovery_choices || [])
const recoveryToken = ref('')
const completedStudy = computed(() => row.value?.task_kind==='prestudy' && (row.value.status==='completed' || (row.value.status==='exited' &&
  row.value.outcome?.result_status==='FIELD_PRESTUDY_COMPLETE')) && row.value.pending_simulations===0 &&
  row.value.contract_compatible===true)
const labels={attribute:'仅恢复归因',stop:'停止',recover:'恢复执行',resume:'继续研究',continue:'启用持续研究',delete:'删除任务',acknowledge:'确认旧进程已结束'}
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
  if (disposed || loading.value || busy.value || deletion.value || renameTarget.value) return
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
  if (!progress.value || stale.value || busy.value || loading.value || deletion.value || renameTarget.value) return false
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
  if (kind === 'delete') {
    deletion.value = row.value
    message.value = ''
    return
  }
  if (!window.confirm(confirmations[kind])) return
  busy.value = true
  message.value = ''
  try {
    const result = await issueTaskAction({
      action:kind, task_id:props.taskId, launch_id, revision,
      ...(token ? {recovery_token:token} : {}),
      ...(actionToken ? {action_token:actionToken} : {})
    })
    message.value = '服务端回执：'+(result.status||labels[kind])+'；请核对实际状态。'
  } catch (e) {
    message.value = e.message+'。结果不确定时请先核对状态，禁止盲目重试。'
  } finally {
    busy.value = false
    await refresh()
  }
}

function editName() {
  if (!row.value?.can_rename || stale.value || busy.value || deletion.value) return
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
    if (result.task_id!==props.taskId || result.task_name!==taskName.value.trim()) throw new Error('任务名称回执不匹配')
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
            title="修改任务名称" aria-label="修改任务名称" :disabled="busy||stale" @click="editName"/>
        </TaskIdentity>
        <TaskState :row="row"/>
        <span class="muted" :title="row.updated_at">更新于 {{ localTime(row.updated_at) }}</span>
      </template>
      <span v-else role="status">{{ loading ? '正在读取任务…' : '暂无可用的任务详情' }}</span>
      <div class="actions">
        <ElButton :icon="Refresh" circle title="刷新任务" aria-label="刷新任务"
          @click="refresh" :disabled="busy||loading"/>
        <template v-if="progress && row">
          <ElButton v-for="kind in row.available_actions" :key="kind" plain
            :type="kind==='delete'?'danger':kind==='stop'?'warning':'default'"
            :disabled="!canAct(kind)" @click="act(kind)">{{ labels[kind]||kind }}</ElButton>
        </template>
      </div>
    </div>
    <ElAlert v-if="error" type="error" :closable="false" show-icon
      :title="(row ? '读取失败，显示上次读取的快照，操作已禁用。' : '读取失败。') + error"/>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <template v-if="row">
      <p v-if="row.pending_simulations>0 && (!progress || !row.slot_activity?.length || row.slot_activity.some(slot=>slot.state==='unavailable'))" class="warn-text">平台在途 {{row.pending_simulations}} · 请核对回执</p>
      <TaskPreflight v-if="recoveryCheck" :check="recoveryCheck" :notice="row.action_notice"/>
      <p v-else-if="row.action_notice && !completedStudy" class="warn-text">{{row.action_notice}}</p>
      <template v-if="progress">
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
      </template>
    </template>
  </section>
  <RouterView v-if="row && verified" :key="row.launch_id" :row="row"/>
</template>

<style scoped>
.task-banner{padding:16px 18px;display:grid;grid-template-columns:minmax(0,1fr);gap:12px}
.task-summary{display:flex;align-items:center;flex-wrap:wrap;gap:10px 20px}
.task-title{max-width:100%}
.task-title :deep(.el-button){width:24px;height:24px;padding:0;flex:none}
.task-title :deep(strong){font-size:17px}
.task-summary>.muted{margin-left:auto;font-size:12px}
.task-banner .actions,.name-actions{display:flex;flex-wrap:wrap;gap:8px;padding:0}
.name-actions{justify-content:flex-end}
.task-banner>p,.task-banner>details{margin:0;padding:0;font-size:13px;overflow-wrap:anywhere}
@media(max-width:800px){
  .task-banner{padding:12px}
  .task-summary{gap:8px 14px}
  .task-summary>.muted{display:none}
  .task-title{width:100%}
}
</style>
