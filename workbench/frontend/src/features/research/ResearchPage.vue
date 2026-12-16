<script setup>
import ResearchLaunchPanel from './ResearchLaunchPanel.vue'
import ResearchTasksPanel from './ResearchTasksPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import './research.css'

const props = defineProps({mode:{type:String,default:'launch'}})
</script>
<template>
  <template v-if="props.mode==='launch'">
    <ResearchLaunchPanel />
    <p class="notice"><RouterLink to="/tasks">查看研究任务</RouterLink></p>
  </template>
  <template v-else-if="props.mode==='history'">
    <p class="notice"><RouterLink to="/tasks">返回研究任务</RouterLink> · 独立查询历史研究证据。</p>
    <CampaignsPanel />
    <ResearchEvidencePanel />
  </template>
  <template v-else>
    <div class="actions"><RouterLink to="/research">新建研究</RouterLink><RouterLink to="/tasks/history">历史研究证据</RouterLink></div>
    <ResearchTasksPanel />
  </template>
</template>
