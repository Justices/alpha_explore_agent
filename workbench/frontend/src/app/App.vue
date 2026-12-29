<script setup>
import { computed, watch } from 'vue'
import { ElButton, ElConfigProvider, ElIcon, ElTag } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { ArrowRight, Refresh } from '@element-plus/icons-vue'
import { navigation, pageByName, taskSections, taskSectionLabel } from './navigation.js'
import NavigationIcon from './NavigationIcon.vue'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../shared/state/workbench.js'
const route = useRoute()
const store = useWorkbenchStore()
const currentPage = computed(() => pageByName[route.name] || pageByName.overview)
const activeGroup = computed(() => navigation.find(group=>group.id===currentPage.value.groupId))
const activePages = computed(() => activeGroup.value.pages.filter(page=>!page[5]))
const taskId = computed(() => route.meta.taskDetail ? route.params.taskId : null)
const taskKind = computed(() => store.taskDetails[taskId.value]?.task_kind)
const viewKey = computed(() => {
  if (taskId.value) return 'task:'+taskId.value
  return ['simulation-results','compare','fields','data-intelligence','data-profile-build'].includes(route.name)
    ? route.fullPath : route.name
})
watch(()=>taskId.value?'task-detail':route.name,name=>{if(name)store.enterPage(name)},{immediate:true})
</script>
<template>
  <ElConfigProvider :locale="zhCn">
  <div class="layout">
    <aside class="sidebar">
      <RouterLink class="brand" to="/overview" aria-label="返回研究总览">
        <span class="logo">α</span><div>ALPHA LAB<small>量化研究工作台</small></div>
      </RouterLink>
      <nav aria-label="工作台导航">
        <template v-for="group in navigation" :key="group.id">
          <RouterLink :to="{name:group.entry}" class="domain-link" :class="{'domain-active':activeGroup===group}"
            :aria-current="activeGroup===group?'true':undefined"><NavigationIcon :name="group.id" />{{ group.label }}</RouterLink>
          <div v-if="group.sidebar && activeGroup===group" class="domain-submenu" role="group" :aria-label="group.label+'子菜单'">
            <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
            <div v-if="taskId" class="task-submenu" role="group" aria-label="当前任务">
              <span>当前任务</span>
              <RouterLink v-for="section in taskSections" :key="section.name" :to="{name:section.name,params:{taskId}}">
                {{ taskSectionLabel(section,taskKind) }}
              </RouterLink>
            </div>
          </div>
        </template>
      </nav>
    </aside>
    <main class="main">
      <header class="page-heading">
        <div class="page-title">
          <h1>{{ currentPage.title }}</h1>
          <template v-if="taskId">
            <ElIcon aria-hidden="true"><ArrowRight /></ElIcon>
            <span>{{ taskSectionLabel(currentPage,taskKind) }}</span>
          </template>
        </div>
        <div class="header-actions">
          <RouterLink class="connection" to="/system">
            <ElTag v-if="store.errors.credentials" type="warning" round>凭证状态未知</ElTag>
            <ElTag v-else-if="!store.credentials" type="info" round>正在读取凭证状态…</ElTag>
            <ElTag v-else-if="store.credentials.authentication_verified" type="success" round>BRAIN 登录已验证</ElTag>
            <ElTag v-else-if="store.credentials.saved" type="warning" round>凭证已保存 · 请登录</ElTag>
            <ElTag v-else-if="store.credentials.configured" type="info" round>BRAIN 凭证已配置 · 登录待验证</ElTag>
            <ElTag v-else type="warning" round>BRAIN 凭证未配置</ElTag>
          </RouterLink>
          <ElButton :loading="store.loading" :icon="Refresh" @click="store.refresh()" :title="store.refreshedAt?'上次读取工作台状态 '+store.refreshedAt:''">
            {{ store.loading ? '刷新中…' : '刷新状态' }}
          </ElButton>
        </div>
      </header>
      <div class="page-body">
        <nav v-if="activePages.length>1 && !activeGroup.sidebar" class="domain-tabs" aria-label="当前业务模块">
          <RouterLink v-for="[name,path,label] in activePages" :key="name" :to="path">{{ label }}</RouterLink>
        </nav>
        <div v-if="!store.credentials && !store.errors.credentials" class="notice" role="status">正在读取登录状态…</div>
        <div v-else-if="!store.credentials" class="notice" role="alert">{{store.errors.credentials}}。请刷新状态后再操作。</div>
        <div v-else-if="route.name!=='system' && store.credentials?.account_ready===false" class="notice">
          请先<RouterLink to="/system">登录 BRAIN</RouterLink>，工作台将自动打开该账号的研究数据。
        </div>
        <template v-else>
          <p v-if="store.credentials.configured&&!store.credentials.pending_scope" role="alert" class="notice warn-text">
            未能核实工作区，暂时无法保存或核对本地待办。请检查部署和账号绑定。
          </p>
          <RouterView :key="[store.credentials.pending_scope,viewKey].join('/')" />
        </template>
      </div>
    </main>
  </div>
  </ElConfigProvider>
</template>
