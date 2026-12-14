import { defineStore } from 'pinia'
import { readAgentStatus, readRecords, readLaunches, readLaunchStatus, readCredentialStatus } from '../api/workbench.js'
import { readTasks } from '../api/research.js'
const readers = {
  agent: readAgentStatus, recordsResult: readRecords, launches: readLaunches,
  launchStatus: readLaunchStatus, credentials: readCredentialStatus, tasks: readTasks
}
export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    agent: null, recordsResult: null, launches: null, launchStatus: null, credentials: null, tasks: null,
    errors: {}, loading: false, refreshedAt: null, requestSequence: 0
  }),
  getters: { records: s => s.recordsResult?.records ?? null },
  actions: {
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
      this.refreshedAt = new Date().toLocaleString('zh-CN')
      this.loading = false
    }
  }
})
