<script setup>
import { onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../shared/state/workbench.js'
const route = useRoute()
const store = useWorkbenchStore()
const pages = {
  overview: ['研究总览', 'Alpha 研究工作台', '读取本地 Agent 和研究记录的真实状态。'],
  research: ['研究任务', '研究任务', '配置研究范围、模型、预算，显式发起预检或研究并核对任务生命周期。'],
  intelligence: ['研究认知', '经济假设与知识资产', '查看已发布研究方向、方法、信号模式与精确来源版本。'],
  prestudy: ['字段预研', '明确 Field ID 的受管预研', '跨 Dataset 选择字段并精确 pin 定义摘要，显式授权真实诊断 Simulation。'],
  feedback: ['反馈待办', '研究反馈人工复核', '检查真实任务反馈，明确审核决定和冻结证据后续操作。'],
  catalog: ['数据目录', '数据目录与画像', '在有效平台 Region / Delay / Universe 内浏览原生 Dataset、Category 与字段分区，保持画像来源清晰。'],
  records: ['手工记录', '项目研究记录', '使用 ETag 安全管理工作台手工记录与 JSON 导入导出。'],
  candidates: ['候选看板', 'Agent Candidate 与手工 Alpha', '按研究范围和指标筛选候选，核对证据来源，再选择最多四条进行对比。'],
  compare: ['指标对比', '指标对比', '最多并排对比四条 Alpha，区分 Agent 权威证据与手工记录。'],
  audit: ['审核与优选', '候选审核', '以已有证据展示候选审核状态，不在前端自行提升资格。']
}
onMounted(() => store.refresh())
</script>
<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand"><span class="logo">α</span><div>ALPHA LAB<small>Vue 模块化试行</small></div></div>
      <div class="navlabel">研究空间</div>
      <nav aria-label="工作台导航">
        <RouterLink to="/overview">▦　研究总览</RouterLink>
        <RouterLink to="/research">◈　研究任务</RouterLink>
        <RouterLink to="/candidates">▥　候选看板</RouterLink>
        <RouterLink to="/compare">▤　指标对比</RouterLink>
        <RouterLink to="/records">▣　手工记录</RouterLink>
        <RouterLink to="/catalog">▤　数据目录</RouterLink>
        <RouterLink to="/intelligence">◇　研究认知</RouterLink>
        <RouterLink to="/feedback">◉　反馈待办</RouterLink>
        <RouterLink to="/prestudy">⌕　字段预研</RouterLink>
        <RouterLink to="/audit">◎　审核与优选</RouterLink>
      </nav>
      <div class="sidebarfoot"><span class="dot"></span> 与现有 Agent 后端共享状态<small>无模拟数据</small></div>
    </aside>
    <div class="main">
      <header>
        <div>研究空间 <span class="sep">/</span> <strong>{{ pages[route.name]?.[0] || '研究总览' }}</strong></div>
        <div class="header-actions">
          <span v-if="store.credentials?.configured" class="tag good">BRAIN 凭证已配置（登录待验证）</span>
          <span v-else-if="store.errors.credentials" class="tag warn">凭证状态未知</span>
          <span v-else class="tag warn">BRAIN 凭证未配置</span>
          <button type="button" :disabled="store.loading" @click="store.refresh()">{{ store.loading ? '刷新中…' : '刷新状态' }}</button>
          <a href="/" class="button primary">旧版完整工作台 ↗</a>
        </div>
      </header>
      <main>
        <section class="hero">
          <div class="eyebrow">WORLDQUANT BRAIN / VUE 3 PILOT</div>
          <h1>{{ pages[route.name]?.[1] || 'Alpha 研究工作台' }}</h1>
          <p>{{ pages[route.name]?.[2] || '' }}</p>
        </section>
        <p class="status" role="status">上次读取：{{ store.refreshedAt || '尚未读取' }}。所有真实平台操作需用户在页面中明确授权，执行结果以服务端回执为准。</p>
        <RouterView />
        <footer>Vue 渐进迁移中 · 与旧版 Workbench 共用后端和研究状态根。</footer>
      </main>
    </div>
  </div>
</template>
