<script setup>
import { ElButton, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import { reactive, toRaw, watch } from 'vue'

const cloneRecord=value=>JSON.parse(JSON.stringify(toRaw(value)))
import { invalidateAlphaEvidence } from './records.js'

const props = defineProps({
  alpha: { type: Object, required: true },
  caseRecord: { type: Object, required: true }
})
const emit = defineEmits(['save','cancel'])
const metricKeys = ['sharpe','fitness','turnover','drawdown','coverage','robustness','costs','local','prod','self','pairwise','weight']
const fields = [
  ['expression','表达式 / Selection / Combo'],['fields','数据字段'],['operators','操作符及组合'],
  ['idea','Idea'],['dataReason','Rationale for data used'],['operatorReason','Rationale for operators used'],
  ['economics','经济含义、失效条件与不确定性'],['settings','固定回测设置与预回测证据'],
  ['receipt','Simulation 回执 / 恢复 ID / 分支引用'],['units','指标单位与口径'],
  ['raRef','RA 终态证据引用'],['localRef','近四年本地自相关预检证据'],
  ['corrRef','平台相关性回读证据'],['pairRef','组内去重证据'],['auditRef','Candidate 完整审计引用'],
  ['preferredRef','Preferred 评估引用'],['submissionNote','人工复核备注']
]
const numeric = ['delay','operatorCount','raCount','corrLimit']
const choices = {
  raFinal:['pending','pass','fail'],localComplete:['pending','pass','fail'],
  pairwise:['pending','pass','fail'],auditStatus:['pending','candidate','failed'],
  preferredStatus:['pending','preferred','failed'],subUniverse:['pending','pass','fail']
}
const form = reactive({})
function reset() {
  for (const key of Object.keys(form)) delete form[key]
  Object.assign(form,cloneRecord(props.alpha),{metrics:{...(props.alpha.metrics||{})}})
  for (const key of metricKeys) form['metric_'+key] = props.alpha.metrics?.[key] ?? ''
}
watch(() => props.alpha, reset, {immediate:true})
function submit() {
  if (!String(form.name || '').trim()) return
  const next = cloneRecord(props.alpha)
  for (const [key,value] of Object.entries(form)) {
    if (key === 'metrics' || key.startsWith('metric_')) continue
    next[key] = value === '' ? null : numeric.includes(key) ? Number(value) : value
  }
  next.metrics = {...(props.alpha.metrics||{})}
  for (const key of metricKeys) {
    const value = form['metric_'+key]
    if (value === '' || value == null) delete next.metrics[key]
    else next.metrics[key] = Number(value)
  }
  invalidateAlphaEvidence(props.alpha,next)
  emit('save',next)
}
</script>

<template>
  <section class="panel record-editor">
    <div class="panel-head"><h2>编辑 Alpha 与审核证据</h2><ElButton @click="emit('cancel')">取消</ElButton></div>
    <p class="notice">修改定义、指标或上游审核证据时，系统按原有依赖链自动失效下游证据。前端不会计算或提升 Candidate / Preferred。</p>
    <form class="form-grid" @submit.prevent="submit">
      <label>记录名称<ElInput v-model="form.name" required /></label>
      <label>BRAIN Alpha ID<ElInput v-model="form.alphaId" /></label>
      <template v-if="caseRecord.workflow==='regular'">
        <label>Dataset<ElInput v-model="form.dataset" /></label><label>Category<ElInput v-model="form.category" /></label>
        <label>Delay<ElInput v-model.number="form.delay" type="number" min="0" /></label><label>Universe<ElInput v-model="form.universe" /></label>
      </template>
      <label v-if="caseRecord.ppa">PPA 操作符调用次数<ElInput v-model.number="form.operatorCount" type="number" min="0" /></label>
      <label v-for="[key,label] in fields" :key="key" class="full">{{ label }}<ElInput type="textarea" resize="vertical" v-model="form[key]" :rows="2" /></label>
      <h3 class="full">回测指标（原始口径）</h3>
      <label v-for="key in metricKeys" :key="key">{{ key }}<ElInput v-model.number="form['metric_'+key]" type="number" step="any" /></label>
      <h3 class="full">RA 与相关性门禁证据</h3>
      <label>RA fail count<ElInput v-model.number="form.raCount" type="number" min="0" /></label>
      <SelectField label="RA 终态" v-model="form.raFinal">
        <ElOption value="pending" label="待补" />
        <ElOption value="pass" label="通过" />
        <ElOption value="fail" label="失败" />
      </SelectField>
      <label>当前相关性阈值（只读）<ElInput :model-value="form.corrLimit ?? '未记录'" readonly /></label>
      <label>策略 SHA-256（只读）<ElInput :model-value="form.policyRef ?? '未记录'" readonly /></label>
      <SelectField v-for="key in ['localComplete','pairwise','auditStatus','preferredStatus','subUniverse']" :key="key" :label="key" v-model="form[key]">
        <ElOption v-for="value in choices[key]" :key="value" :value="value" :label="value" />
      </SelectField>
      <div class="actions full"><ElButton native-type="submit" type="primary">保存并按依赖链失效证据</ElButton><ElButton @click="emit('cancel')">取消</ElButton></div>
    </form>
  </section>
</template>
