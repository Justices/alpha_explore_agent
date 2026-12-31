import { ElMessage } from 'element-plus'
import 'element-plus/es/components/message/style/css'

function show(type, message, options = {}) {
  if (!message) return null
  return ElMessage({
    type,
    message: String(message),
    duration: type === 'error' ? 4500 : 2800,
    showClose: type === 'error',
    grouping: true,
    ...options
  })
}

export const notifySuccess = (message, options) => show('success', message, options)
export const notifyWarning = (message, options) => show('warning', message, options)
export const notifyError = (message, options) => show('error', message, options)
export const notifyInfo = (message, options) => show('info', message, options)
