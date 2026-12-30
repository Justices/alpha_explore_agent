import { computed, ref, shallowRef, watch } from 'vue'

async function digest(text) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, '0')).join('')
}

// Older tabs saved either a bare operation ID or "research" + the serialized request.
function savedOperation(raw) {
  if (!raw) return null
  const value = raw.startsWith('{') ? JSON.parse(raw) : {id:raw}
  if (typeof value.id !== 'string' || !/^[0-9a-f]{32}$/.test(value.id)) throw new Error('无效的研究操作号')
  return {id:value.id, fingerprint:value.fingerprint,
    taskId:typeof value.taskId==='string' && /^[0-9a-f]{32}$/.test(value.taskId) ? value.taskId : undefined}
}

export function useLaunchOperation(store, request) {
  const pendingSlot = store.pendingSlot('workbench.research.pending')
  const lastSlot = store.pendingSlot('workbench.research.confirmed')
  const pending = shallowRef(null), last = shallowRef(null), receipt = shallowRef(null)
  const conflict = shallowRef(null)
  const storageError = ref(''), fingerprint = ref(''), allowRepeat = ref(false)
  const pendingId = computed(() => pending.value?.id)
  const lastId = computed(() => last.value?.id)
  const existingTaskId = computed(() => fingerprint.value && fingerprint.value === conflict.value?.fingerprint
    ? conflict.value.taskId : null)
  const duplicate = computed(() => !!existingTaskId.value ||
    (!!fingerprint.value && fingerprint.value === last.value?.fingerprint))
  const repeatTarget = computed(() => existingTaskId.value || (duplicate.value ? last.value?.taskId : null))
  const blocked = computed(() => !!pending.value || !!storageError.value)
  const canLaunch = computed(() => !!store.credentials?.pending_scope && !blocked.value &&
    !!fingerprint.value && (!duplicate.value || (allowRepeat.value && !!repeatTarget.value)))

  // Only the normalized launch payload participates. A search, a preview or whitespace
  // edits must not turn the same confirmation into a fresh request.
  watch(() => request.value && JSON.stringify(request.value), async (text, _, onCleanup) => {
    let current = true
    onCleanup(() => { current = false })
    fingerprint.value = ''
    allowRepeat.value = false
    if (!text) return
    try {
      const hash = await digest(text)
      if (current) fingerprint.value = hash
    } catch {
      if (current) storageError.value = '无法核对研究参数，已暂停启动。请刷新页面后重试。'
    }
  }, {immediate:true})

  async function restore() {
    try {
      pending.value = savedOperation(pendingSlot.get())
      last.value = savedOperation(lastSlot.get())
      const old = pending.value?.fingerprint
      if (typeof old === 'string' && old.startsWith('research{')) {
        pending.value = {id:pending.value.id, fingerprint:await digest(old.slice('research'.length))}
      }
    } catch {
      storageError.value = '无法识别保存的研究操作，请先核对研究任务和启动历史。'
    }
  }

  function begin() {
    if (!canLaunch.value || pendingSlot.get()) throw new Error('请先核对原研究操作。')
    const operation = {id:crypto.randomUUID().replaceAll('-', ''), fingerprint:fingerprint.value}
    pendingSlot.save(JSON.stringify(operation))
    pending.value = operation
    receipt.value = null
    allowRepeat.value = false
    return operation.id
  }

  // A conflict names a different task. Never record it as an acceptance of this operation.
  function settle(id, result, rejection = null) {
    if (!id || (result && (!result.accepted || result.operation_id !== id))) return
    const isPending = pendingId.value === id
    if (!isPending && !(result && !pendingId.value && id === lastId.value)) return
    const original = isPending ? pending.value : last.value
    const stale = rejection?.code === 'DUPLICATE_TARGET_CHANGED' || result?.deleted
    if (result) {
      last.value = {...original, taskId:result.task_id}
      receipt.value = result
      if (isPending) conflict.value = null
    } else if (rejection?.existingTaskId) {
      conflict.value = {fingerprint:original.fingerprint, taskId:rejection.existingTaskId}
    }
    if (stale) {
      if (conflict.value?.fingerprint === original.fingerprint) conflict.value = null
      if (last.value?.fingerprint === original.fingerprint) last.value = null
    }
    pending.value = null
    allowRepeat.value = false
    try {
      if (isPending && savedOperation(pendingSlot.get())?.id !== id) throw new Error()
      if (stale && !last.value) lastSlot.clear()
      else if (result) lastSlot.save(JSON.stringify(last.value))
      if (isPending) pendingSlot.clear()
    } catch {
      storageError.value = '浏览器未能更新本次操作记录，请刷新页面核对原操作号。'
    }
  }

  return { pendingId, lastId, receipt, storageError, blocked, duplicate, existingTaskId, repeatTarget,
    allowRepeat, canLaunch, restore, begin, settle }
}
