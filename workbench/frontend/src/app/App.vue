<script setup>
import { computed, watch } from 'vue'
import { navigation, pageByName } from './navigation.js'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../shared/state/workbench.js'
const route = useRoute()
const store = useWorkbenchStore()
const currentPage = computed(() => pageByName[route.name] || pageByName.overview)
const activeGroup = computed(() => currentPage.value.groupId)
const activePages = computed(() => navigation.find(group=>group.id===activeGroup.value)?.pages.filter(page=>!page[5])||[])
watch(()=>route.name,name=>{if(name)store.enterPage(name)},{immediate:true})
</script>
<template>
  <div class="layout">
    <aside class="sidebar">
      <RouterLink class="brand" to="/overview" aria-label="返回研究总览">
        <span class="logo">α</span><div>ALPHA LAB<small>量化研究工作台</small></div>
      </RouterLink>
      <div class="sidebar-caption">WORKSPACE NAVIGATION</div>
      <nav aria-label="工作台导航">
        <template v-for="group in navigation" :key="group.id">
          <RouterLink :to="{name:group.entry}" class="domain-link" :class="{'domain-active':activeGroup===group.id}"
            :aria-current="activeGroup===group.id?'true':undefined">{{ group.label }}</RouterLink>
          <div v-if="group.id==='data'&&activeGroup==='data'" class="domain-submenu" aria-label="数据画像子菜单">
            <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
          </div>
        </template>
      </nav>
      <div class="sidebarfoot">
        <span class="dot"></span> 与现有 Agent 后端共享状态
        <small>本地工作台 · 无模拟数据</small>
      </div>
    </aside>
    <div class="main">
      <header>
        <div class="breadcrumb">
          <span>{{ currentPage.group }}</span><span class="sep">/</span>
          <strong>{{ currentPage.label }}</strong>
        </div>
        <div class="header-actions">
          <span v-if="store.credentials?.configured" class="tag good">BRAIN 凭证已配置（登录待验证）</span>
          <span v-else-if="store.errors.credentials" class="tag warn">凭证状态未知</span>
          <span v-else class="tag warn">BRAIN 凭证未配置</span>
          <button type="button" :disabled="store.loading" @click="store.refresh()">{{ store.loading ? '刷新中…' : '刷新状态' }}</button>
        </div>
      </header>
      <main>
        <section class="hero">
          <div class="eyebrow">WORLDQUANT BRAIN / ALPHA RESEARCH</div>
          <h1>{{ currentPage.title }}</h1>
          <p>{{ currentPage.description }}</p>
        </section>
        <p class="status" role="status">上次读取：{{ store.refreshedAt || '尚未读取' }}。所有真实平台操作需用户在页面中明确授权，执行结果以服务端回执为准。</p>
        <nav v-if="activePages.length>1&&activeGroup!=='data'" class="domain-tabs" aria-label="当前业务模块">
          <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
        </nav>
        <RouterView :key="['task-detail','simulation-results','compare','fields','data-intelligence','data-profile-build'].includes(route.name)?route.fullPath:route.name" />
        <footer>ALPHA LAB · 本地工作台与 Agent 共用研究状态根。</footer>
      </main>
    </div>
  </div>
</template>
