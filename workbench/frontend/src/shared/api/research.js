import { getJson, postJson } from './http.js'
import { catalogSettings, catalogDatasets } from './catalog.js'
export async function listModels() {
  const { body } = await getJson('/api/models')
  if (!Array.isArray(body?.entries)) throw new Error('模型注册中心格式无效')
  return body.entries
}
export const platformSettings = (refresh = false) => catalogSettings({refresh})
export const platformDatasets = (args) => catalogDatasets(args, {category:args.category || '',signal:args.signal})
export async function readSlots() { return (await getJson('/api/slots')).body }
export async function readTasks() {
  const { body } = await getJson('/api/tasks')
  if (!Array.isArray(body?.items)) throw new Error('受管任务列表格式无效')
  return body
}
export async function readSummary(id, taskId) {
  return (await getJson('/api/research-summary?' + new URLSearchParams({ id, task_id: taskId || '' }))).body
}
export async function issuePlan(payload) { return (await postJson('/api/plan', payload)).body }
export async function issueLaunch(payload) { return (await postJson('/api/launch', payload)).body }
export async function issueTaskAction(payload) { return (await postJson('/api/tasks', payload)).body }
export async function issueResearchAction(payload) { return (await postJson('/api/research', payload)).body }
export async function saveCredentials({ username, password }) {
  return (await postJson('/api/credentials', { username: username.trim(), password })).body
}
