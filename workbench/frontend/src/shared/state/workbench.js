import { defineStore } from 'pinia'
import { readAgentStatus, readRecords, readLaunches, readCredentialStatus } from '../api/workbench.js'

const readers = {
  agent: readAgentStatus,
  recordsResult: readRecords,
  launches: readLaunches,
  credentials: readCredentialStatus
}

export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    agent: null,
    recordsResult: null,
    launches: null,
    credentials: null,
    errors: {},
    loading: false,
    refreshedAt: null,
    requestSequence: 0
  }),
  getters: {
    records: (state) => state.recordsResult?.records ?? null
  },
  actions: {
    async refresh() {
      const sequence = ++this.requestSequence
      this.loading = true
      const keys = Object.keys(readers)
      const results = await Promise.allSettled(keys.map((key) => readers[key]()))
      // A slower request must not overwrite a newer refresh response.
      if (sequence !== this.requestSequence) return
      const errors = {}
      results.forEach((result, index) => {
        const key = keys[index]
        if (result.status === 'fulfilled') {
          this[key] = result.value
        } else {
          this[key] = null
          errors[key] = result.reason?.message || '未知读取错误'
        }
      })
      this.errors = errors
      this.refreshedAt = new Date().toLocaleString('zh-CN')
      this.loading = false
    }
  }
})
