<script setup>
import { computed, ref } from 'vue'
import { ElButton, ElDialog, ElInput } from 'element-plus'
import 'element-plus/es/components/dialog/style/css'
import 'element-plus/es/components/input/style/css'
import { issueTaskAction } from '../../shared/api/research.js'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import TaskIdentity from './TaskIdentity.vue'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['cancel', 'deleted', 'failed'])
const store = useWorkbenchStore()
const input = ref(null)
const confirmation = ref('')
const submitting = ref(false)
const matches = computed(() => confirmation.value !== '' && confirmation.value === props.row.task_id)

async function removeTask() {
  if (submitting.value || !matches.value) return
  const { task_id, action_launch_id, action_revision, action_tokens, available_actions } = props.row
  if (!available_actions?.includes('delete') || !action_tokens?.delete || !action_launch_id || !action_revision) {
    emit('failed', '删除凭据已失效，请刷新任务后重试。')
    return
  }
  submitting.value = true
  try {
    const result = await issueTaskAction({
      action:'delete', task_id, launch_id:action_launch_id, revision:action_revision, action_token:action_tokens.delete
    })
    if (result.task_id !== task_id || !result.deleted) throw new Error('无法核对删除回执')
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
    @opened="input?.focus()" @update:model-value="visible => { if (!visible && !submitting) emit('cancel') }">
    <TaskIdentity :row="row" />
    <p class="warning">本地研究记录和回测证据将永久删除，无法恢复。已发送的平台操作不会撤销。</p>
    <p v-if="row.model_preflight?.pending?.length" class="warning">仍有未结算的模型调用，删除后将失去本地核对依据。</p>
    <p v-if="row.pending_simulations" class="warning">仍有 {{row.pending_simulations}} 项平台回测待核对。</p>
    <code class="task-id">{{row.task_id}}</code>
    <label for="delete-task-confirmation">输入上方完整任务编号确认删除</label>
    <ElInput id="delete-task-confirmation" ref="input" v-model="confirmation" autocomplete="off"
      placeholder="完整任务编号" :disabled="submitting" @keydown.enter.prevent="removeTask" />
    <p v-if="confirmation && !matches" class="error" role="alert">任务编号不匹配</p>
    <template #footer>
      <div class="actions">
        <ElButton :disabled="submitting" @click="emit('cancel')">取消</ElButton>
        <ElButton type="danger" :loading="submitting" :disabled="!matches || submitting" @click="removeTask">确认删除</ElButton>
      </div>
    </template>
  </ElDialog>
</template>

<style scoped>
.warning { margin: 12px 0; color: var(--el-color-warning); line-height: 1.6; }
.task-id { display: block; user-select: all; overflow-wrap: anywhere; padding: 10px; margin-bottom: 16px; border-radius: 6px; background: var(--bg); color: var(--text); }
label { display: block; margin-bottom: 7px; }
.error { margin: 6px 0 0; }
.actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
