<script setup>
import { computed, watch } from 'vue'
import { navigation, pageByName } from './navigation.js'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../shared/state/workbench.js'
const route = useRoute()
const store = useWorkbenchStore()
const currentPage = computed(() => pageByName[route.name] || pageByName.overview)
const activeGroup = computed(() => currentPage.value.groupId)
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
        <section v-for="(group,index) in navigation" :key="group.id"
          class="nav-group" :class="{'nav-group-active':activeGroup===group.id}"
          :aria-label="group.label">
          <div class="nav-group-heading">
            <span class="nav-index">{{ String(index+1).padStart(2,'0') }}</span>
            <div class="nav-group-copy">
              <div class="navlabel">{{ group.label.replace(/^\\d+ · /,'') }}</div>
              <small>{{ group.description }}</small>
            </div>
            <span v-if="activeGroup===group.id" class="group-indicator" aria-label="当前模块"></span>
          </div>
          <RouterLink v-for="[name,path,label] in group.pages" :key="name" :to="path"
            :aria-current="route.name===name?'page':undefined">
            <span class="nav-link-marker"></span><span>{{ label }}</span>
          </RouterLink>
        </section>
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
        <RouterView :key="route.name" />
        <footer>ALPHA LAB · 本地工作台与 Agent 共用研究状态根。</footer>
      </main>
    </div>
  </div>
</template>
