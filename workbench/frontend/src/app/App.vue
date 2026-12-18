<script setup>
import { computed, watch } from 'vue'
import { navigation, pageByName } from './navigation.js'
import NavigationIcon from './NavigationIcon.vue'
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
      <nav aria-label="工作台导航">
        <template v-for="group in navigation" :key="group.id">
          <RouterLink :to="{name:group.entry}" class="domain-link" :class="{'domain-active':activeGroup===group.id}"
            :aria-current="activeGroup===group.id?'true':undefined"><NavigationIcon :name="group.id" />{{ group.label }}</RouterLink>
          <div v-if="group.id==='data'&&activeGroup==='data'" class="domain-submenu" aria-label="数据画像子菜单">
            <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
          </div>
        </template>
      </nav>
    </aside>
    <main class="main">
      <header class="page-heading">
        <h1>{{ currentPage.title }}</h1>
        <div class="header-actions">
          <RouterLink class="connection" to="/system">
            <span v-if="store.errors.credentials" class="tag warn">凭证状态未知</span>
            <span v-else-if="!store.credentials" class="tag">正在读取凭证状态…</span>
            <span v-else-if="store.credentials.configured" class="tag">BRAIN 凭证已配置 · 登录待验证</span>
            <span v-else class="tag warn">BRAIN 凭证未配置</span>
          </RouterLink>
          <button type="button" :disabled="store.loading" @click="store.refresh()" :title="store.refreshedAt?'上次读取工作台状态 '+store.refreshedAt:''">
            {{ store.loading ? '刷新中…' : '刷新状态' }}
          </button>
        </div>
      </header>
      <div class="page-body">
        <nav v-if="activePages.length>1&&activeGroup!=='data'" class="domain-tabs" aria-label="当前业务模块">
          <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
        </nav>
        <RouterView :key="['task-detail','simulation-results','compare','fields','data-intelligence','data-profile-build'].includes(route.name)?route.fullPath:route.name" />
      </div>
    </main>
  </div>
</template>
