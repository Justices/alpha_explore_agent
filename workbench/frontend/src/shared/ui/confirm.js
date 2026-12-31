import { h } from 'vue'
import { ElMessageBox } from 'element-plus'
import 'element-plus/es/components/message-box/style/css'

let active = false

// Structured, XSS-safe confirmation dialog built on Element Plus ElMessageBox.
// Prevents double-stacked dialogs and always resolves to a boolean.
export async function confirmAction({
  title = '确认操作',
  message = '',
  details = [],
  warning = '',
  confirmText = '确认',
  cancelText = '取消',
  tone = 'primary'
} = {}) {
  if (active) return false
  active = true
  try {
    const validDetails = details.filter(item => item && item.value !== undefined && item.value !== null && item.value !== '')
    const children = []
    if (message) children.push(h('p', message))
    if (validDetails.length) {
      children.push(
        h(
          'dl',
          { class: 'workbench-confirm__details' },
          validDetails.flatMap(item => [
            h('dt', item.label),
            h('dd', item.mono ? { class: 'mono' } : null, String(item.value))
          ])
        )
      )
    }
    if (warning) {
      children.push(
        h(
          'div',
          {
            class: [
              'workbench-confirm__warning',
              tone === 'danger' ? 'workbench-confirm__warning--danger' : ''
            ].filter(Boolean).join(' ')
          },
          warning
        )
      )
    }
    const body = children.length ? h('div', { class: 'workbench-confirm__body' }, children) : ''
    const confirmButtonClass =
      tone === 'danger' ? 'el-button--danger'
        : tone === 'warning' ? 'el-button--warning'
          : 'el-button--primary'
    await ElMessageBox.confirm(body, title, {
      confirmButtonText: confirmText,
      cancelButtonText: cancelText,
      confirmButtonClass,
      customClass: 'workbench-confirm',
      closeOnClickModal: false,
      closeOnPressEscape: true,
      autofocus: false,
      showClose: true
    })
    return true
  } catch (error) {
    if (error === 'cancel' || error === 'close') return false
    throw error
  } finally {
    active = false
  }
}

export function isConfirmOpen() {
  return active
}
