<script setup>
import { taskValue as show } from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

defineProps({row:{type:Object,required:true}})
</script>

<template>
  <StatePanel title="执行设置">
    <p v-if="row.task_scope?.objective">目标 {{row.task_scope.objective}}</p>
    <dl class="settings">
      <div v-if="row.task_scope?.category"><dt>分类</dt><dd>{{row.task_scope.category}}</dd></div>
      <div v-if="row.task_scope?.max_batches!=null"><dt>每个数据集最多批次</dt><dd>{{show(row.task_scope.max_batches)}}</dd></div>
      <div><dt>Lead</dt><dd>{{show(row.models?.lead)}}</dd></div>
      <div><dt>Executor</dt><dd>{{show(row.models?.executor)}}</dd></div>
      <div><dt>槽位配额</dt><dd>{{show(row.slots)}}</dd></div>
      <div><dt>当前执行契约</dt><dd>{{row.contract_compatible?'兼容':'不可恢复或未确认'}}</dd></div>
    </dl>
    <OnDemandDetails label="任务编号与原始状态">
      <p class="mono wrap">{{row.task_id}}</p>
      <p>{{row.workflow}} · {{row.status}} · {{row.outcome?.result_status||row.outcome?.status||'未知'}}</p>
    </OnDemandDetails>
    <OnDemandDetails label="阶段观测与原始证据">
      <pre class="detail">{{JSON.stringify({stages:row.pipeline_stages,metrics:row.pipeline_metrics,
        outcome:row.outcome,recovery:row.recovery,errors:row.errors},null,2)}}</pre>
    </OnDemandDetails>
    <OnDemandDetails label="启动编号与完整请求范围">
      <p class="mono wrap">{{show(row.launch_id)}}</p>
      <pre class="detail">{{JSON.stringify(row.task_scope,null,2)}}</pre>
    </OnDemandDetails>
    <OnDemandDetails label="原始命令参数（只读）">
      <pre class="detail">{{JSON.stringify(row.args,null,2)}}</pre>
    </OnDemandDetails>
  </StatePanel>
</template>

<style scoped>
.settings{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:14px;margin:0 17px 14px;padding:14px 0;border-block:1px solid var(--line)}
dt{font-size:13px;color:var(--muted)}
dd{margin:2px 0 0;overflow-wrap:anywhere}
</style>
