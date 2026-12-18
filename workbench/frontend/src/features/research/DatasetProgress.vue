<script setup>
import { computed, ref } from 'vue'
import { ElInput, ElProgress, ElTag } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import 'element-plus/es/components/progress/style/css'

const props = defineProps({ datasets: { type: Array, required: true } })
const search = ref('')
const visible = computed(() => {
  const query = search.value.trim().toLowerCase()
  return query ? props.datasets.filter(d => d.dataset_id.toLowerCase().includes(query)) : props.datasets
})
const stages = {
  scheduled: ['待调度'], preparing: ['准备字段','primary'], analyzing: ['分析字段','primary'],
  planning: ['构建假设','primary'], generating: ['生成表达式','success'], waiting: ['待回测','primary'],
  submitted: ['等待读回','success'], read_back: ['已读回'], finished: ['本批结束'],
  blocked: ['待核对','warning'], paused: ['已暂停','warning'], unknown: ['暂无数据']
}
function percentage(row) {
  const {analyzed_fields:done,total_fields:total}=row
  return Number.isSafeInteger(done) && done>=0 && Number.isSafeInteger(total) && total>0 && done<=total
    ? Math.floor(100*done/total) : null
}
</script>

<template>
  <StatePanel title="Dataset 进度" class="dataset-progress">
    <template #actions>
      <span class="muted caption">字段取当前或最近一批，已生成按任务累计</span>
      <ElInput v-if="datasets.length>8 || search" v-model="search" :prefix-icon="Search"
        clearable placeholder="搜索 Dataset" aria-label="搜索 Dataset" size="small"/>
    </template>
    <div class="scroll data-table-scroll" :tabindex="datasets.length>8 ? 0 : undefined">
      <table aria-label="各 Dataset 执行进度">
        <thead><tr>
          <th scope="col">Dataset</th><th scope="col">状态</th><th scope="col">字段分析</th>
          <th scope="col" class="amount">已生成（条）</th><th scope="col" class="amount">待回测（条）</th>
        </tr></thead>
        <tbody>
          <tr v-for="item in visible" :key="item.dataset_id">
            <th scope="row" class="dataset">
              {{item.dataset_id}} <small v-if="item.universe">{{item.universe}}</small>
            </th>
            <td class="stage">
              <ElTag round size="small" :type="stages[item.stage]?.[1] || 'info'">{{ stages[item.stage]?.[0] || '暂无数据' }}</ElTag>
            </td>
            <td class="field">
              <div class="analysis">
                <span class="small-label">字段分析</span>
                <ElProgress v-if="percentage(item)!=null" :percentage="percentage(item)" :show-text="false"
                  :aria-label="item.dataset_id+' 字段分析'" :stroke-width="7" color="var(--teal)" />
                <span v-else class="no-data"></span>
                <span class="fraction" v-if="item.total_fields!=null">
                  <b>{{item.analyzed_fields ?? '—'}}</b> / {{item.total_fields}}
                </span>
                <span class="fraction" v-else>—</span>
              </div>
            </td>
            <td class="amount">
              <span class="small-label">已生成（条）</span>{{item.published_expressions ?? '—'}}
            </td>
            <td class="amount" :class="{waiting:item.waiting_expressions>0}">
              <span class="small-label">待回测（条）</span>{{item.waiting_expressions ?? '—'}}
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!visible.length" class="notice" role="status">没有匹配的 Dataset</p>
    </div>
  </StatePanel>
</template>

<style scoped>
.caption{font-size:12px;margin-left:auto}
.el-input{width:min(205px,100%)}
.dataset-progress{container-type:inline-size}
.data-table-scroll{max-height:66vh}
table{table-layout:fixed}
th,td{padding:11px 17px}
thead th{width:15%}
thead th:first-child{width:27%}
thead th:nth-child(2){width:14%}
thead th:nth-child(3){width:29%}
.dataset{white-space:normal;overflow-wrap:anywhere;color:var(--text);font-size:14px;font-weight:600;background:none}
.dataset small{display:inline-block;color:var(--muted);font-size:11px;font-weight:400;margin-left:6px}
tbody tr:hover{background:#152132}
.analysis{display:flex;align-items:center;gap:14px}
.el-progress,.no-data{flex:1;min-width:0}
.el-progress :deep(.el-progress-bar__outer){background:var(--line)}
.fraction{min-width:68px;text-align:right;font-size:13px;color:var(--muted)}
.fraction b{color:var(--text)}
.amount{text-align:right}
td.amount{font-weight:600;font-size:15px}
.waiting{color:var(--teal)}
.small-label{display:none}
@container (max-width:740px){
  .caption{margin-left:0}
  .data-table-scroll{max-height:none}
  thead{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip-path:inset(50%)}
  table,tbody{display:block}
  tbody tr{border-top:1px solid var(--line);display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);padding:12px;gap:9px 14px}
  td,th{border:0;padding:0}
  .dataset{grid-column:1/-1;grid-row:1;padding-right:95px}
  .stage{grid-column:2;grid-row:1;text-align:right}
  .field{grid-column:1/-1}
  .small-label{display:inline;color:var(--muted);font-size:12px;font-weight:400}
  .analysis{gap:8px}
  .amount{display:flex;justify-content:space-between;align-items:center;gap:4px;flex-wrap:wrap}
}
</style>
