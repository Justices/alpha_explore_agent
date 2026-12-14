<script setup>
import { onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../shared/state/workbench.js'

const route = useRoute()
const store = useWorkbenchStore()
const pages = {
  overview: ['研究总览', 'Alpha 研究工作台', '从本地 Agent 和记录接口读取实际研究状态。'],
  research: ['研究任务', '研究任务', '查看 Regular、Super 和指定 Alpha 优化的已保存状态。'],
  audit: ['审核与优选', '候选审核', '以真实审计状态展示缺口，不在前端制造准入结论。']
}
onMounted(() => store.refresh())
</script>

<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand"><span class="logo">α</span><div>ALPHA LAB<small>Vue 模块化试行</small></div></div>
      <div class="navlabel">只读页面</div>
      <nav aria-label="工作台导航">
        <RouterLink to="/overview">▦　研究总览</RouterLink>
        <RouterLink to="/research">◈　研究任务</RouterLink>
        <RouterLink to="/audit">◎　审核与优选</RouterLink>
      </nav>
      <div class="sidebarfoot"><span class="dot"></span> 本地服务 / API 同源<small>无模拟数据 · 不执行写操作</small></div>
    </aside>
    <div class="main">
      <header>
        <div>研究空间 <span class="sep">/</span> <strong>{{ pages[route.name]?.[0] || '研究总览' }}</strong></div>
        <div class="header-actions">
          <span v-if="store.credentials?.configured" class="tag good">已配置 BRAIN 凭证（未验证登录）</span>
          <span v-else-if="store.errors.credentials" class="tag warn">凭证状态未知</span>
          <span v-else class="tag warn">BRAIN 凭证未配置</span>
          <button type="button" :disabled="store.loading" @click="store.refresh()">{{ store.loading ? '正在刷新…' : '刷新数据' }}</button>
          <a href="/" class="button primary">旧版完整工作台 ↗</a>
        </div>
      </header>
      <main>
        <section class="hero">
          <div class="eyebrow">WORLDQUANT BRAIN / VUE 3 PILOT / READ-ONLY</div>
          <h1>{{ pages[route.name]?.[1] || 'Alpha 研究工作台' }}</h1>
          <p>{{ pages[route.name]?.[2] || '' }}</p>
        </section>
        <p class="status" role="status">上次读取：{{ store.refreshedAt || '尚未读取' }}。各板块接口错误独立呈现，成功不代表平台操作获得授权。</p>
        <RouterView />
        <footer>Vue 试行版 · 只读 · 与旧版共用当前本地工作台后端和状态根。</footer>
      </main>
    </div>
  </div>
</template>
