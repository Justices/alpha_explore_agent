<script setup>
import {computed} from 'vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {telemetrySummary} from './task-telemetry.js'
const props=defineProps({row:{type:Object,required:true}})
const stats=computed(()=>{
  const m=telemetrySummary(props.row)
  const values=[]
  if (m.http>0 || m.rateLimited>0 || m.httpErrors>0) {
    values.push(['连接请求',m.http],['限流',m.rateLimited],['请求异常',m.httpErrors])
  }
  if (m.samples>0 && (m.modelReturned>0 || m.modelFailed>0 || m.tokenIn>0 || m.tokenOut>0)) {
    values.push(['模型返回',m.modelReturned],['模型失败',m.modelFailed],['输入 Token',m.tokenIn],['输出 Token',m.tokenOut])
  }
  if (m.blockedSamples>0 && m.blockedMs>0) values.push(['槽位等待',Math.round(m.blockedMs)+' ms'])
  return values.filter(([,value])=>value!=null && value!==0)
})
</script>
<template>
  <OnDemandDetails v-if="stats.length" label="运行效率" class="telemetry">
    <dl>
      <div v-for="[label,value] in stats" :key="label">
        <dt>{{label}}</dt><dd>{{value.toLocaleString('zh-CN')}}</dd>
      </div>
    </dl>
    <small class="muted">请求按连接统计，模型与等待时间取自近期日志。</small>
  </OnDemandDetails>
</template>
<style scoped>
.telemetry{margin:0 17px 14px;font-size:13px}
dl{display:flex;flex-wrap:wrap;gap:8px 24px;margin:10px 0}
dl div{display:flex;gap:8px}
dt{color:var(--muted)}
dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
</style>
