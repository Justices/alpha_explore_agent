import { createRouter, createWebHashHistory } from 'vue-router'
import { pageByName, taskSections } from './navigation.js'

const taskViews = {
  'task-detail': () => import('../features/research/TaskProgress.vue'),
  'task-results': () => import('../features/research/TaskResults.vue'),
  'task-events': () => import('../features/research/TaskEvents.vue'),
  'task-config': () => import('../features/research/TaskConfig.vue')
}

export const createWorkbenchRouter = (history = createWebHashHistory('/')) => createRouter({
  history,
  scrollBehavior(to,from,saved){ return saved || {top:0} },
  routes:[
    {path:'/',redirect:'/overview'},
    {path:'/overview',name:'overview',component:()=>import('../features/overview/OverviewPage.vue')},
    {path:'/research',name:'research',component:()=>import('../features/research/ResearchPage.vue'),props:{mode:'launch'}},
    {path:'/tasks',name:'tasks',component:()=>import('../features/research/ResearchPage.vue'),props:{mode:'tasks'}},
    {path:'/tasks/history',name:'history',component:()=>import('../features/research/ResearchPage.vue'),props:{mode:'history'}},
    {
      path:pageByName['task-detail'].path, component:()=>import('../features/research/TaskDetailPage.vue'),
      props:true, meta:{taskDetail:true},
      children:taskSections.map(({name,path})=>({name,path,component:taskViews[name]}))
    },
    {path:'/data/build',name:'data-profile-build',component:()=>import('../features/cognition/DataProfileBuildPage.vue')},
    {path:'/data/fields',name:'fields',component:()=>import('../features/catalog/LocalFieldProfilesPage.vue')},
    {path:'/system',name:'system',component:()=>import('../features/system/SystemPage.vue')},
    {path:'/system/database',name:'database',component:()=>import('../features/system/DatabasePage.vue')},
    {path:'/results/simulations',name:'simulation-results',component:()=>import('../features/results/SimulationResultsPage.vue')},
    {path:'/candidates',name:'candidates',component:()=>import('../features/candidates/CandidatesPage.vue'),props:{qualification:'candidate'}},
    {path:'/results/preferred',name:'preferred',component:()=>import('../features/candidates/CandidatesPage.vue'),props:{qualification:'preferred'}},
    {path:'/compare',name:'compare',component:()=>import('../features/compare/ComparePage.vue')},
    {path:'/records',name:'records',component:()=>import('../features/records/RecordsPage.vue')},
    {path:'/catalog',name:'catalog',component:()=>import('../features/catalog/CatalogPage.vue'),props:{area:'platform'}},
    {path:'/data-intelligence',name:'data-intelligence',component:()=>import('../features/catalog/CatalogPage.vue'),props:{area:'cognition'}},
    {path:'/intelligence',name:'intelligence',component:()=>import('../features/intelligence/IntelligencePage.vue')},
    {path:'/knowledge/methods',name:'methods',component:()=>import('../features/intelligence/IntelligencePage.vue'),props:{initialMode:'research_method'}},
    {path:'/feedback',name:'feedback',component:()=>import('../features/feedback/FeedbackPage.vue')},
    {path:'/prestudy',name:'prestudy',component:()=>import('../features/prestudy/FieldPrestudyPage.vue')},
    {path:'/audit',name:'audit',component:()=>import('../features/audit/AuditPage.vue')},
    {path:'/:pathMatch(.*)*',redirect:'/overview'}
  ]
})
