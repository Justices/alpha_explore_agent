import { defineStore } from 'pinia'
import { readAgentStatus, readRecords, readLaunches, readLaunchStatus, readCredentialStatus } from '../api/workbench.js'
import { readTasks, readSlots } from '../api/research.js'
const readers = {
  recordsResult: readRecords, credentials: readCredentialStatus
}
export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    agent: null, recordsResult: null, launches: null, launchStatus: null, credentials: null, tasks: null, slots: null,
    errors: {}, loading: false, refreshedAt: null, requestSequence: 0,
    launchRequestSequence: 0, agentRequestSequence: 0
  }),
  getters: { records: s => s.recordsResult?.records ?? null },
  actions: {
    async refreshLaunchState() {
      const sequence = ++this.launchRequestSequence
      const results = await Promise.allSettled([readLaunchStatus(), readLaunches(), readTasks(), readSlots()])
      if (sequence !== this.launchRequestSequence) return
      const errors = { ...this.errors }
      if (results[0].status === 'fulfilled') { this.launchStatus = results[0].value; delete errors.launchStatus }
      else { this.launchStatus = null; errors.launchStatus = results[0].reason?.message || '启动状态读取失败' }
      if (results[1].status === 'fulfilled') { this.launches = results[1].value; delete errors.launches }
      else { this.launches = null; errors.launches = results[1].reason?.message || '启动历史读取失败' }
      if (results[2].status === 'fulfilled') { this.tasks = results[2].value; delete errors.tasks }
      else { this.tasks = null; errors.tasks = results[2].reason?.message || '受管任务读取失败' }
      if (results[3].status === 'fulfilled') { this.slots = results[3].value; delete errors.slots }
      else { this.slots = null; errors.slots = results[3].reason?.message || '槽位状态读取失败' }
      this.errors = errors
    },
    async refreshAgentState() {
      const sequence = ++this.agentRequestSequence
      try {
        const value = await readAgentStatus()
        if (sequence !== this.agentRequestSequence) return
        this.agent = value
        const errors = { ...this.errors }; delete errors.agent; this.errors = errors
      } catch (error) {
        if (sequence !== this.agentRequestSequence) return
        this.agent = null
        this.errors = { ...this.errors, agent: error?.message || 'Agent 状态读取失败' }
      }
    },
    async refresh() {
      const sequence = ++this.requestSequence
      this.loading = true
      const keys = Object.keys(readers)
      const results = await Promise.allSettled(keys.map(key => readers[key]()))
      if (sequence !== this.requestSequence) return
      const errors = {}
      results.forEach((r, i) => {
        const key = keys[i]
        if (r.status === 'fulfilled') this[key] = r.value
        else { this[key] = null; errors[key] = r.reason?.message || '未知读取错误' }
      })
      this.errors = errors
      await Promise.all([this.refreshAgentState(), this.refreshLaunchState()])
      if (sequence !== this.requestSequence) return
      this.refreshedAt = new Date().toLocaleString('zh-CN')
      this.loading = false
    }
  }
})
