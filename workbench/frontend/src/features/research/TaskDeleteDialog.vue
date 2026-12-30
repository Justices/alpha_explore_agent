<script setup>
import { ref } from 'vue'
import { ElButton, ElDialog } from 'element-plus'
import 'element-plus/es/components/dialog/style/css'
import { issueTaskAction } from '../../shared/api/research.js'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import TaskIdentity from './TaskIdentity.vue'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['cancel', 'deleted', 'failed'])
const store = useWorkbenchStore()
const cancelButton = ref(null)
const submitting = ref(false)

async function removeTask() {
  if (submitting.value) return
  const { task_id, action_launch_id, action_revision, contract_version, available_actions } = props.row
  if (!available_actions?.includes('delete') || !task_id || !action_launch_id || !action_revision || !Number.isInteger(contract_version)) {
    emit('failed', '任务状态已变化，请刷新后重试。')
    return
  }
  submitting.value = true
  try {
    const result = await issueTaskAction({
      action:'delete', task_id, launch_id:action_launch_id, revision:action_revision, confirm:true, contract_version
    })
    if (result.task_id !== task_id || result.deleted !== true) throw new Error('无法核对删除回执')
    store.forgetTaskDetail(task_id)
    emit('deleted', task_id)
  } catch (e) {
    emit('failed', e.message + '。请先核对最新任务状态。')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <ElDialog :model-value="true" append-to-body title="删除任务" width="min(460px, calc(100vw - 32px))"
    :show-close="!submitting" :close-on-click-modal="false" :close-on-press-escape="!submitting"
    @opened="cancelButton?.$el.focus()" @update:model-value="visible => { if (!visible && !submitting) emit('cancel') }">
    <div class="target">
      <TaskIdentity :row="row" />
      <code class="task-id">{{row.task_id}}</code>
    </div>
    <p>确定从工作台删除此任务吗？删除后无法恢复，数据库会保留必要的审计证据。</p>
    <p v-if="row.status==='queued'">任务将移出队列，不再启动。</p>
    <p>已发送的平台操作不会撤销。删除前服务端会再次核对任务状态和外部请求。</p>
    <p v-if="row.model_usage?.unknown>0 || row.model_usage?.in_flight>0" class="warning">仍有未结算的模型调用，请先核对调用结果。</p>
    <p v-if="row.pending_groups>0" class="warning">仍有 {{row.pending_groups}} 组平台回测待核对。</p>
    <template #footer>
      <div class="actions">
        <ElButton ref="cancelButton" :disabled="submitting" @click="emit('cancel')">取消</ElButton>
        <ElButton type="danger" :loading="submitting" :disabled="submitting" @click="removeTask">确认删除</ElButton>
      </div>
    </template>
  </ElDialog>
</template>

<style scoped>
.target { padding: 12px; border-radius: 6px; background: var(--bg); color: var(--text); }
.task-id { display: block; user-select: all; overflow-wrap: anywhere; margin-top: 6px; font-size: 12px; }
p { margin: 10px 0 0; line-height: 1.6; }
.warning { color: var(--el-color-warning); }
.actions { display: flex; justify-content: flex-end; gap: 8px; }
.actions .el-button--danger {
  --el-button-text-color: var(--bg);
  --el-button-hover-text-color: var(--bg);
  --el-button-active-text-color: var(--bg);
  font-weight: 600;
}
</style>
