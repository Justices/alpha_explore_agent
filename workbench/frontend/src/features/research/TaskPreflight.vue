<script setup>
import { computed } from 'vue'
import { localTime } from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

const props=defineProps({check:{type:Object,required:true},notice:String})
const pending=computed(()=>props.check.pending || [])
const summary=computed(()=>{
  const check=props.check
  const names=[...new Set([...pending.value.map(item=>item.dataset_id), ...Object.keys(check.dataset_blocks||{})].filter(Boolean))]
  const parts=[]
  const subject=names.length>1 ? names.length+' 个数据集' : names[0]
  const isolated=Object.keys(check.blocked||{}).length || Object.keys(check.dataset_blocks||{}).length
  if (subject) parts.push(subject + (isolated && !check.global_error ? ' 已隔离' : ''))
  if (check.global_error) parts.push('恢复受阻')
  if (check.attribution_pending) parts.push('待归因 '+check.attribution_pending+' 批')
  if (pending.value.some(item=>!item.response_present)) parts.push('缺少原响应，禁止重发')
  else if (pending.value.length) parts.push('模型调用待核对 '+pending.value.length+' 次')
  if (check.attribution_ready>0) parts.push('可单独恢复 '+check.attribution_ready+' 批')
  return parts.join(' · ')
})
</script>
<template>
  <div v-if="summary" class="preflight" role="region" aria-label="恢复前检查">
    <OnDemandDetails :label="summary">
      <p v-if="notice || check.global_error">{{check.global_error || notice}}</p>
      <p v-for="entry in pending" :key="entry.call_id">
        <time v-if="entry.started_at" :datetime="entry.started_at">{{localTime(entry.started_at)}} · </time>
        {{entry.dataset_id || '未确认 Dataset'}} · {{entry.task==='attribute_results'?'回测归因':entry.task}}
        · {{entry.status==='UNKNOWN'?'结果未知':'未结算'}} · {{entry.response_present?'原响应待核验':'缺少原响应'}}
        <code>{{entry.call_id}}</code>
      </p>
      <template v-for="(reason,dataset) in check.dataset_blocks" :key="dataset">
        <p v-if="!check.blocked?.[dataset]">{{dataset}} · {{reason}}</p>
      </template>
      <p v-if="check.attribution_pending">可单独恢复 {{check.attribution_ready}} 批。归因复用原回测结果，未结算的调用须先核对回执。</p>
    </OnDemandDetails>
  </div>
</template>
<style scoped>
.preflight{padding:5px 12px;border-radius:6px;background:var(--el-color-warning-light-9);color:var(--el-color-warning);overflow-wrap:anywhere;font-size:13px}
.preflight :deep(details){margin:0}
.preflight :deep(summary){color:inherit;line-height:1.6}
.preflight p{margin:6px 0;color:var(--muted);line-height:1.6}
code{display:inline-block;max-width:100%;white-space:normal;font-size:12px}
</style>
