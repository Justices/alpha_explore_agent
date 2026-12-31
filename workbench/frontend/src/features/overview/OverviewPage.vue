<script setup>
import { ElAlert, ElButton, ElEmpty, ElIcon, ElSkeleton } from 'element-plus'
import { computed, watch } from 'vue'
import { Plus, DataBoard, DataAnalysis } from '@element-plus/icons-vue'
import 'element-plus/es/components/empty/style/css'
import 'element-plus/es/components/skeleton/style/css'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { readTaskPage } from '../../shared/api/research.js'
import { usePagedQuery } from '../../shared/state/usePagedQuery.js'
import { localTime } from '../../shared/ui/research-labels.js'
import CapacitySummary from '../../shared/ui/CapacitySummary.vue'
import TaskIdentity from '../research/TaskIdentity.vue'
import TaskState from '../research/TaskState.vue'

const store = useWorkbenchStore()
const { result, items, error, loading, refresh } = usePagedQuery(args => readTaskPage({ ...args, page: 1, pageSize: 5 }))
watch(() => store.refreshVersion, () => { if (!loading.value) refresh() })

const attentionStatuses = new Set(['execution_unknown', 'unresolved', 'blocked', 'failed', 'error'])
const isAttention = row => attentionStatuses.has(row.status) || attentionStatuses.has(row.run_status) || row.pending_groups > 0
const attentionCount = computed(() => items.value.filter(isAttention).length)
const runningCount = computed(() => items.value.filter(row => ['running', 'queued', 'recovering'].includes(row.status)).length)
const sortedItems = computed(() => {
  const flagged = items.value.filter(isAttention)
  const rest = items.value.filter(row => !isAttention(row))
  return [...flagged, ...rest]
})
</script>

<template>
  <section v-if="result" class="kpi-strip" aria-label="研究状态概览">
    <div class="kpi-card">
      <span>总任务数</span>
      <strong>{{ result.total ?? '—' }}</strong>
      <small class="muted">当前工作区已记录</small>
    </div>
    <div class="kpi-card" :class="{ 'kpi-warn': attentionCount > 0 }">
      <span>需关注（近 5 条）</span>
      <strong>{{ attentionCount }}</strong>
      <small class="muted">{{ attentionCount > 0 ? '含待核对 / 失败 / 阻塞项' : '近期更新无明显异常' }}</small>
    </div>
    <div class="kpi-card">
      <span>活跃调度（近 5 条）</span>
      <strong>{{ runningCount }}</strong>
      <small class="muted">排队、运行或恢复中</small>
    </div>
    <div class="kpi-card">
      <span>队列状态</span>
      <strong>{{ result.slots?.queue_paused === true ? '暂停' : result.slots?.queue_paused === false ? '正常' : '未知' }}</strong>
      <small class="muted">
        <template v-if="result.slots?.queued != null">排队 {{ result.slots.queued }} 项</template>
        <template v-else>等待容量回报</template>
      </small>
    </div>
  </section>

  <ElAlert v-if="error" class="overview-error" type="error" :closable="false" show-icon title="任务和容量读取失败">
    {{ result ? '以下是上次读取的内容，可能已过期。' : '' }}{{ error }}
    <ElButton text :disabled="loading" @click="refresh">重新读取</ElButton>
  </ElAlert>

  <div class="overview">
    <section class="panel recent">
      <div class="panel-head">
        <h2>最近更新的任务</h2>
        <RouterLink to="/tasks">全部任务<span v-if="result">（{{ result.total }}）</span></RouterLink>
      </div>
      <div v-if="loading && !result" class="notice" role="status">正在读取任务…<ElSkeleton :rows="3" aria-hidden="true" /></div>
      <ElEmpty v-else-if="result && !items.length" :image-size="70" description="还没有任务。可以先查看字段画像，或直接新建研究。" />
      <RouterLink
        v-for="row in sortedItems"
        :key="row.task_id"
        :to="{ name: 'task-detail', params: { taskId: row.task_id } }"
        class="recent-row"
        :class="{ 'row-attention': isAttention(row) }"
      >
        <TaskIdentity :row="row" />
        <div class="row-meta">
          <TaskState :row="row" />
          <small class="muted" :title="row.updated_at || row.created_at">
            {{ row.updated_at ? '更新' : '创建' }} {{ localTime(row.updated_at || row.created_at) }}
          </small>
        </div>
      </RouterLink>
    </section>

    <aside class="overview-side">
      <section class="panel capacity">
        <div class="panel-head"><h2>回测容量</h2><RouterLink to="/system">管理队列</RouterLink></div>
        <CapacitySummary v-if="!error || result" :capacity="result?.slots" :loading="loading" />
      </section>

      <nav class="quick-start" aria-label="常用操作">
        <RouterLink class="start" to="/research">
          <ElIcon aria-hidden="true"><Plus /></ElIcon>
          <strong>新建研究</strong><span>探索或优化 Alpha</span>
        </RouterLink>
        <RouterLink to="/data/fields">
          <ElIcon aria-hidden="true"><DataBoard /></ElIcon>
          <strong>查看字段画像</strong><span>查字段定义和六维诊断</span>
        </RouterLink>
        <RouterLink to="/results/simulations">
          <ElIcon aria-hidden="true"><DataAnalysis /></ElIcon>
          <strong>查看回测成果</strong><span>查 Alpha 指标与回测状态</span>
        </RouterLink>
      </nav>
    </aside>
  </div>
</template>

<style scoped>
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}
.kpi-card {
  display: grid;
  gap: 2px;
  padding: 14px 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
}
.kpi-card > span {
  font-size: 12px;
  color: var(--text-secondary);
}
.kpi-card strong {
  font: 700 24px/1.25 var(--font-mono);
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}
.kpi-card.kpi-warn {
  border-color: var(--color-warning-soft-2);
  background: color-mix(in srgb, var(--color-warning-soft) 45%, var(--bg-surface));
}
.kpi-card.kpi-warn strong {
  color: var(--color-warning);
}
.kpi-card small {
  font-size: 12px;
}
.overview-error {
  margin-bottom: var(--space-4);
}
.overview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(260px, 320px);
  gap: var(--space-4);
  align-items: start;
}
.overview-side {
  display: grid;
  gap: var(--space-3);
}
.overview-side .panel {
  margin-bottom: 0;
}
.recent-row {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(175px, 42%);
  gap: 10px;
  align-items: center;
  border-top: 1px solid var(--border-subtle);
  padding: 14px 40px 14px 19px;
  text-decoration: none;
  color: var(--text-primary);
}
.recent-row.row-attention {
  box-shadow: inset 3px 0 var(--color-warning);
}
.recent-row::after,
.quick-start a::after {
  content: '›';
  position: absolute;
  right: 16px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 22px;
  color: var(--text-secondary);
}
.recent-row:hover,
.quick-start a:hover {
  background: var(--bg-hover);
}
.recent-row:focus-visible {
  outline-offset: -3px;
}
.row-meta small {
  display: block;
  margin-top: 3px;
}
.quick-start {
  display: grid;
  gap: var(--space-2);
}
.quick-start a {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  column-gap: 12px;
  padding: 13px 36px 13px 14px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  border-radius: var(--radius-lg);
  text-decoration: none;
  color: var(--text-primary);
}
.quick-start .el-icon {
  grid-row: 1 / 3;
  align-self: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--color-info-soft);
  color: #a4c9f6;
  font-size: 18px;
}
.quick-start .start {
  background: var(--color-primary-soft);
  border-color: var(--border-accent);
}
.quick-start .start .el-icon {
  background: var(--color-primary-soft-2);
  color: var(--color-primary);
}
.quick-start .start strong,
.quick-start .start::after {
  color: var(--color-primary);
}
.quick-start strong {
  font-size: 14px;
}
.quick-start span {
  color: var(--text-secondary);
  font-size: 12px;
}
@media (max-width: 1030px) {
  .overview {
    grid-template-columns: 1fr;
  }
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .quick-start {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 680px) {
  .quick-start {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 7px;
  }
  .quick-start a {
    grid-template-columns: 1fr;
    padding: 10px 4px;
    text-align: center;
  }
  .quick-start .el-icon,
  .quick-start span,
  .quick-start a::after {
    display: none;
  }
  .quick-start strong {
    font-size: 13px;
  }
  .recent-row {
    grid-template-columns: 1fr;
  }
  .row-meta {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  }
  .row-meta small {
    margin-top: 0;
  }
}
</style>
