<script setup>
import { computed } from 'vue'

const props=defineProps({row:{type:Object,required:true}})
const reasons={
  CONTRACT_MISMATCH:'原任务的执行契约不兼容',
  OWNER_EXIT_REQUIRED:'仍有执行代次尚未关闭',
  ACCOUNT_NOT_RECONCILED:'账号状态尚未核对'
}
const blocked=computed(()=>props.row.blocked_reason)
</script>

<template>
  <div v-if="blocked || row.model_usage?.unknown>0 || row.model_usage?.in_flight>0" class="preflight" role="region" aria-label="待核对事项">
    <p v-if="blocked">原请求核对受阻 · {{reasons[blocked] || blocked}}</p>
    <p v-if="row.model_usage?.unknown>0">有 {{row.model_usage.unknown}} 次模型调用结果未知，请核对原调用，勿重复发送。</p>
    <p v-if="row.model_usage?.in_flight>0">仍有 {{row.model_usage.in_flight}} 次模型调用在途。</p>
  </div>
</template>

<style scoped>
.preflight{padding:8px 12px;border-radius:6px;background:var(--el-color-warning-light-9);color:var(--el-color-warning);overflow-wrap:anywhere;font-size:13px}
.preflight p{margin:0;line-height:1.6}
</style>
