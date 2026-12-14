import { createRouter, createWebHashHistory } from 'vue-router'

export default createRouter({
  history: createWebHashHistory('/vue/'),
  routes: [
    { path: '/', redirect: '/overview' },
    {
      path: '/overview',
      name: 'overview',
      component: () => import('../features/overview/OverviewPage.vue')
    },
    {
      path: '/research',
      name: 'research',
      component: () => import('../features/research/ResearchPage.vue')
    },
    {
      path: '/audit',
      name: 'audit',
      component: () => import('../features/audit/AuditPage.vue')
    },
    { path: '/:pathMatch(.*)*', redirect: '/overview' }
  ]
})
