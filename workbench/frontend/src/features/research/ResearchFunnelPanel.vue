<script setup>
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {computed} from 'vue'
import {attributionLabel} from './research-evidence.js'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
const props=defineProps({summary:{type:Object,default:null},attemptsPageSize:{type:Number,default:20},
  reviewsPageSize:{type:Number,default:20},attemptsBusy:{type:Boolean,default:false}})
const emit=defineEmits(['page','size','review-page','review-size'])
const totals=computed(()=>props.summary?.research_funnel_totals)
const attempts=computed(()=>Array.isArray(props.summary?.research_attempts)?props.summary.research_attempts:[])
const labels={model_reported_unresolved:'模型未给出可执行方案',static_rejected:'静态校验未通过',
  review_revision_exhausted:'复核修订次数用尽',economic_review_rejected:'经济依据复核未通过',
  review_evidence_invalid:'复核依据无效',construction_incomplete:'表达式构造未完成',
  generation_rejected:'表达式生成被拒绝',no_selected_hypothesis:'未选择有依据的假设',
  budget_limited:'预算受限',execution_or_qualification_pending:'执行或资格待恢复',
  generation_incomplete:'生成未完成',admitted_families:'已有通过校验的假设组',
  generation_unresolved:'生成未决',evidence_unavailable:'缺少漏斗证据'}
const count=(row,key)=>row?.research_funnel?.[key]??row?.[key]??'—'
</script>
<template>
  <section v-if="summary" class="panel campaign-funnel" aria-label="研究漏斗与尝试记录">
    <h3>Dataset 复盘与批次记录</h3>
    <article v-for="review in summary.dataset_reviews || []" :key="review.review_id" class="card">
      <h4>{{review.dataset_id}} · {{review.selection?.alpha_id || '未选来源'}}</h4>
      <p>{{review.summary}}</p><p>{{review.selection_reason}}</p>
    </article>
    <div v-if="summary.dataset_reviews_page?.total" role="group" aria-label="Dataset 复盘分页">
      <PaginationControls :result="summary.dataset_reviews_page" :page-size="reviewsPageSize" :busy="attemptsBusy"
        :sizes="[10,20,50,100]" @page="emit('review-page',$event)" @size="emit('review-size',$event)" />
    </div>
    <p v-if="totals" class="notice">共尝试 {{totals.attempt_count}} 次，{{totals.observed_attempt_count}} 次有统计记录，{{totals.missing_attempt_count}} 次缺少记录。字段按批次累计，回测读回后仍需独立评估信号和资格。</p>
    <div class="stats" v-if="totals?.counts">
      <div v-for="[key,label] in [['target_fields','字段探索次数'],['selected_anchors','选中假设起点'],['admitted_families','通过校验的假设组'],['published_expressions','发布表达式'],['readback_alpha_count','回测已读回']]" :key="key" class="stat"><span>{{label}}</span><strong>{{totals.counts[key]??'—'}}</strong></div>
    </div>
    <p v-if="totals?.counts?.unselected_anchors!=null" class="notice">
      {{totals.counts.unselected_anchors}} 个字段次未被选作假设起点，可能参与其他字段的组合。
      每组独立信号生成 1 条表达式，每组对照实验生成 3 条。
    </p>
    <div v-if="summary.dataset_funnels?.length" class="scroll" tabindex="0">
      <table aria-label="各数据集表达式生成与回测"><thead><tr>
        <th>Dataset</th><th>探索字段次</th><th>选中起点</th><th>未选中</th>
        <th>假设组通过 / 拒绝</th><th>发布表达式</th><th>回测读回</th>
      </tr></thead><tbody>
        <tr v-for="item in summary.dataset_funnels" :key="item.dataset_id">
          <td>{{item.dataset_id}}</td><td>{{item.target_fields}}</td><td>{{item.selected_anchors}}</td>
          <td>{{item.unselected_anchors}}</td><td>{{item.admitted_families}} / {{item.rejected_families}}</td>
          <td>{{item.published_expressions}}</td><td>{{item.readback_alpha_count}}</td>
        </tr>
      </tbody></table>
    </div>
    <OnDemandDetails v-if="totals?.failure_counts && Object.keys(totals.failure_counts).length" label="查看失败分类">
      <p v-for="(count,reason) in totals.failure_counts" :key="reason">{{labels[reason] || reason}} · {{count}}</p>
    </OnDemandDetails>
    <div v-if="attempts.length" class="scroll"><table><thead><tr><th>尝试</th><th>Dataset / 范围</th><th>状态</th><th>归因</th><th>字段 / 假设</th><th>假设组通过 / 拒绝</th><th>发布表达式</th></tr></thead>
      <tbody><tr v-for="(row,index) in attempts" :key="row.attempt+':'+row.item_index+':'+index">
        <td>{{row.attempt??'历史序号未知'}}</td><td>{{row.dataset_id}} · {{row.region}} D{{row.delay}} {{row.universe}}</td>
        <td>{{row.attempt_status}} · {{labels[row.generation_outcome]||'未知'}}</td><td>{{attributionLabel(row.attribution)}}</td>
        <td>{{count(row,'target_fields')}} / {{count(row,'selected_anchors')}}</td>
        <td>{{count(row,'admitted_families')}} / {{count(row,'rejected_families')}}</td>
        <td>{{count(row,'published_expressions')}}</td>
      </tr></tbody></table></div>
    <PaginationControls v-if="summary.research_attempts_page" :result="summary.research_attempts_page" :page-size="attemptsPageSize" :busy="attemptsBusy" :sizes="[10,20,50,100]" @page="emit('page',$event)" @size="emit('size',$event)" />
    <p class="muted">尝试记录由服务端按页返回；完整历史仍保留在原始 Campaign 证据中。</p>
  </section>
</template>

<style scoped>
.campaign-funnel > h3 { margin: 16px 17px 0; }
.campaign-funnel > .stats { grid-template-columns: repeat(auto-fit, minmax(min(100%, 145px), 1fr)); margin-bottom: 4px; }
.campaign-funnel .notice { line-height: 1.65; }
</style>
