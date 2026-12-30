<script setup>
import {scopeLabel,statusLabel} from '../../shared/ui/research-labels.js'
import {computed} from 'vue'
import {attributionLabel} from './research-evidence.js'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
const props=defineProps({summary:{type:Object,default:null},attemptsPageSize:{type:Number,default:20},
  reviewsPageSize:{type:Number,default:20},attemptsBusy:{type:Boolean,default:false}})
const emit=defineEmits(['page','size','review-page','review-size'])
const attempts=computed(()=>Array.isArray(props.summary?.research_attempts)?props.summary.research_attempts:[])
const labels={model_reported_unresolved:'模型未给出可执行方案',static_rejected:'静态校验未通过',
  review_revision_exhausted:'复核修订次数用尽',economic_review_rejected:'经济依据复核未通过',
  review_evidence_invalid:'复核依据无效',construction_incomplete:'表达式构造未完成',
  generation_rejected:'表达式生成被拒绝',no_selected_hypothesis:'未选择有依据的假设',
  budget_limited:'预算受限',execution_or_qualification_pending:'执行或资格待恢复',
  generation_incomplete:'生成未完成',admitted_families:'已有通过校验的假设组',
  generation_unresolved:'生成未决',evidence_unavailable:'缺少漏斗证据'}
</script>
<template>
  <section v-if="summary" class="panel campaign-funnel" aria-label="研究漏斗与尝试记录">
    <h3>Dataset 复盘与批次记录 <small v-if="summary.task_id" class="muted" :title="summary.task_id">· 任务 {{summary.task_id.slice(0,8)}}</small></h3>
    <p class="notice">共 {{summary.research_attempts_page.total}} 次尝试，{{summary.dataset_reviews_page.total}} 份 Dataset 复盘。</p>
    <article v-for="review in summary.dataset_reviews || []" :key="review.review_id" class="card">
      <h4>{{review.dataset_id}} · {{review.selection?.alpha_id || '未选来源'}}</h4>
      <p v-if="review.summary">{{review.summary}}</p><p>{{review.selection_reason}}</p>
      <p v-if="review.branch">优化分支 {{statusLabel(review.child_status || review.branch)}}</p>
    </article>
    <div v-if="summary.dataset_reviews_page?.total" role="group" aria-label="Dataset 复盘分页">
      <PaginationControls :result="summary.dataset_reviews_page" :page-size="reviewsPageSize" :busy="attemptsBusy"
        :sizes="[10,20,50,100]" @page="emit('review-page',$event)" @size="emit('review-size',$event)" />
    </div>
    <div v-if="attempts.length" class="scroll" tabindex="0">
      <table aria-label="研究批次与归因">
        <thead><tr><th>尝试</th><th>Dataset / 范围</th><th>批次记录状态</th><th>生成结论</th><th>归因</th><th>发布表达式</th></tr></thead>
        <tbody><tr v-for="row in attempts" :key="row.batch_id">
          <td>{{row.attempt}}</td>
          <td>{{row.dataset_id || '—'}} · {{scopeLabel(row)}}</td>
          <td>{{statusLabel(row.attempt_status)}}<div class="muted">{{row.reason}}</div></td>
          <td>{{labels[row.generation_outcome] || row.generation_outcome || '尚无结论'}}</td>
          <td>{{attributionLabel(row.attribution)}}</td><td>{{row.published_expressions ?? '未知'}}</td>
        </tr></tbody>
      </table>
    </div>
    <PaginationControls v-if="summary.research_attempts_page" :result="summary.research_attempts_page" :page-size="attemptsPageSize" :busy="attemptsBusy" :sizes="[10,20,50,100]" @page="emit('page',$event)" @size="emit('size',$event)" />
    <p class="muted">发布表达式数来自各批次，实际回测与读回请查任务回测成果。</p>
  </section>
</template>

<style scoped>
.campaign-funnel > h3 { margin: 16px 17px 0; }
.campaign-funnel .notice { line-height: 1.65; }
</style>
