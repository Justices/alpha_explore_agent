<script setup>
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {computed} from 'vue'
import {telemetrySummary} from './task-telemetry.js'
const props=defineProps({row:{type:Object,required:true}})
const m=computed(()=>telemetrySummary(props.row))
const show=value=>value==null?'未知':typeof value==='number'?value.toLocaleString('zh-CN',{maximumFractionDigits:2}):value
const names={OPERATORS:'算子',DATASETS:'Dataset',DATA_FIELDS:'Field'}
</script>
<template>
  <OnDemandDetails class="detail" label="运行效率 · HTTP / 目录缓存 / 模型用量 / 槽位等待">
    <p class="notice">只读观测，不作为执行准入或资格证据。连接级数据可能因重启或清理不可用；模型与槽位只统计近期启动日志样本，不是任务累计。</p>
    <p>连接状态：{{show(m.connection)}} · 实际 HTTP {{show(m.http)}} · Transport 尝试 {{show(m.attempts)}} · HTTP 429 {{show(m.rateLimited)}} · 请求异常 {{show(m.httpErrors)}}</p>
    <p>连接观测等待：Session 锁 {{show(m.lockWaitMs)}} ms · 重试 {{show(m.retryWaitMs)}} ms（累计观测时间，非任务墙钟时间）</p>
    <div class="scroll"><table aria-label="目录查询与网络请求"><thead><tr><th>目录</th><th>逻辑读取</th><th>Case 命中</th><th>Task 命中</th><th>共享命中</th><th>平台读取事件</th><th>实际 HTTP</th></tr></thead>
    <tbody><tr v-for="item in m.catalog" :key="item.endpoint"><td>{{names[item.endpoint]}}</td><td>{{show(item.lookups)}}</td><td>{{show(item.caseHits)}}</td><td>{{show(item.taskHits)}}</td><td>{{show(item.sharedHits)}}</td><td>{{show(item.fetches)}}</td><td>{{show(item.http)}}</td></tr></tbody></table></div>
    <p>近期日志样本 {{show(m.samples)}} · 模型返回 {{show(m.modelReturned)}} · 失败 {{show(m.modelFailed)}} · Token 已知/未知 {{show(m.usageKnown)}} / {{show(m.usageUnknown)}}</p>
    <p>已报告 Token：输入 {{show(m.tokenIn)}} · 输出 {{show(m.tokenOut)}} · 缓存输入 {{show(m.cachedTokens)}} · 非缓存输入 {{show(m.uncachedTokens)}} · 缓存比例 {{m.cacheRate==null?'未知':show(m.cacheRate*100)+'%'}}</p>
    <p>槽位阻塞观测：{{show(m.blockedMs)}} ms / {{show(m.blockedSamples)}} 个区间（非任务完整运行时间）</p>
  </OnDemandDetails>
</template>
