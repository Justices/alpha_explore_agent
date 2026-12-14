<script setup>
import {computed} from 'vue'
const props=defineProps({summary:{type:Object,default:null}})
const totals=computed(()=>props.summary?.research_funnel_totals)
const attempts=computed(()=>Array.isArray(props.summary?.research_attempts)?props.summary.research_attempts.slice(-20).reverse():[])
const labels={generation_rejected:'表达式生成被拒绝',no_selected_hypothesis:'未选择有依据的假设',
  budget_limited:'预算受限',execution_or_qualification_pending:'执行或资格待恢复',
  generation_incomplete:'生成未完成',admitted_families:'已有接纳家族',
  generation_unresolved:'生成未决',evidence_unavailable:'缺少漏斗证据'}
const count=(row,key)=>row?.research_funnel?.[key]??'—'
</script>
<template>
  <section v-if="totals" class="panel" aria-label="研究漏斗与尝试记录">
    <h3>研究漏斗 · 逐次尝试</h3>
    <p class="notice">尝试 {{totals.attempt_count}} 次 · 有漏斗证据 {{totals.observed_attempt_count}} 次 · 缺失 {{totals.missing_attempt_count}} 次。以下为各次观察累计，不是去重字段数，也不是经济有效性或资格通过证明。</p>
    <div class="stats" v-if="totals.counts">
      <div v-for="[key,label] in [['target_fields','字段探索次数'],['selected_anchors','选中假设锚点'],['admitted_families','接纳家族'],['published_expressions','发布表达式'],['readback_alpha_count','已汇总 Alpha ID']]" :key="key" class="stat"><span>{{label}}</span><strong>{{totals.counts[key]??'—'}}</strong></div>
    </div>
    <p class="notice" v-if="totals.failure_counts">构造/静态/审核失败分类：{{JSON.stringify(totals.failure_counts)}}</p>
    <div v-if="attempts.length" class="scroll"><table><thead><tr><th>尝试</th><th>Dataset / 范围</th><th>状态</th><th>字段 / 假设</th><th>接纳 / 拒绝家族</th><th>发布表达式</th></tr></thead>
      <tbody><tr v-for="(row,index) in attempts" :key="row.attempt+':'+row.item_index+':'+index">
        <td>{{row.attempt??'历史序号未知'}}</td><td>{{row.dataset_id}} · {{row.region}} D{{row.delay}} {{row.universe}}</td>
        <td>{{row.attempt_status}} · {{labels[row.generation_outcome]||'未知'}}</td>
        <td>{{count(row,'target_fields')}} / {{count(row,'selected_anchors')}}</td>
        <td>{{count(row,'admitted_families')}} / {{count(row,'rejected_families')}}</td>
        <td>{{count(row,'published_expressions')}}</td>
      </tr></tbody></table></div>
    <p class="muted">最近最多 20 次尝试预览；完整历史保留在下方服务端复盘 JSON。</p>
  </section>
</template>
