<script setup>
import { computed } from 'vue'
import { scopeLabel, statusLabel } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

const props=defineProps({row:{type:Object,required:true}})
const scope=computed(()=>props.row.task_scope)
const execution=computed(()=>{
  const {task_id,workflow,mode,status,run_status,research_id,campaign_id,launch_id,launch_status,
    generation,session_status,stop_requested_at,stop_reason,contract_version,revision}=props.row
  return {task_id,workflow,mode,status,run_status,research_id,campaign_id,launch_id,launch_status,
    generation,session_status,stop_requested_at,stop_reason,contract_version,revision}
})
</script>

<template>
  <StatePanel title="执行设置">
    <p v-if="row.objective">目标 {{row.objective}}</p>
    <dl class="settings">
      <div v-if="scope"><dt>研究范围</dt><dd>{{scopeLabel(scope)}}</dd></div>
      <div v-if="scope?.alpha_id"><dt>来源 Alpha</dt><dd>{{scope.alpha_id}}</dd></div>
      <div v-if="scope?.category"><dt>分类</dt><dd>{{scope.category}}</dd></div>
      <div v-if="scope?.dataset_ids?.length"><dt>已指定数据集</dt><dd>{{scope.dataset_ids.join('、')}}</dd></div>
      <div v-if="scope?.max_batches!=null"><dt>{{row.mode==='campaign'?'每个数据集最多批次':'批次上限'}}</dt><dd>{{scope.max_batches}}</dd></div>
      <div v-if="scope?.goal_criteria"><dt>自动停止条件</dt><dd>
        {{scope.goal_criteria.qualification}} 达到 {{scope.goal_criteria.count}} 个
        <span v-if="scope.goal_criteria.margin_gt_bp!=null"> · Margin &gt; {{scope.goal_criteria.margin_gt_bp}} bp</span>
        · {{scope.goal_criteria.include_optimizations?'含直属优化成果':'仅根研究'}}
      </dd></div>
      <div v-if="scope?.max_iterations!=null"><dt>迭代上限</dt><dd>{{scope.max_iterations}}</dd></div>
      <div v-if="row.budget?.limits?.simulations!=null"><dt>回测预算（条）</dt><dd>{{row.budget.limits.simulations}}</dd></div>
      <div v-if="scope?.lead"><dt>Lead 模型</dt><dd>{{scope.lead}}</dd></div>
      <div v-if="scope?.executor"><dt>Executor 模型</dt><dd>{{scope.executor}}</dd></div>
      <div><dt>申请槽位</dt><dd>{{row.slots ?? '—'}}</dd></div>
      <div><dt>当前执行契约</dt><dd>{{row.contract_compatible===true?'兼容':row.contract_compatible===false?'不兼容':'待核对'}}</dd></div>
      <div><dt>启动代次</dt><dd>{{row.generation ?? '—'}} · {{statusLabel(row.launch_status)}}</dd></div>
      <div v-if="row.session_status"><dt>研究会话</dt><dd>{{statusLabel(row.session_status)}}</dd></div>
    </dl>
    <OnDemandDetails label="任务编号与原始状态">
      <pre class="detail">{{JSON.stringify(execution,null,2)}}</pre>
    </OnDemandDetails>
    <OnDemandDetails v-if="row.request" label="原始请求范围">
      <pre class="detail">{{JSON.stringify(row.request,null,2)}}</pre>
    </OnDemandDetails>
    <OnDemandDetails v-if="row.model_usage" label="模型用量原始记录">
      <pre class="detail">{{JSON.stringify(row.model_usage,null,2)}}</pre>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.settings{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:14px;margin:0 17px 14px;padding:14px 0;border-block:1px solid var(--line)}
dt{font-size:13px;color:var(--muted)}
dd{margin:2px 0 0;overflow-wrap:anywhere}
</style>
