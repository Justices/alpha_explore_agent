<script setup>
import ResearchLaunchPanel from './ResearchLaunchPanel.vue'
import ResearchTasksPanel from './ResearchTasksPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import LaunchMonitorPanel from './LaunchMonitorPanel.vue'
import './research.css'

const props = defineProps({mode:{type:String,default:'launch'}})
</script>
<template>
  <template v-if="props.mode==='launch'">
    <ResearchLaunchPanel />
    <p class="notice"><RouterLink to="/tasks">查看任务监督器、Campaign、回执及恢复操作</RouterLink></p>
  </template>
  <template v-else>
  <LaunchMonitorPanel />
  <CampaignsPanel />
  <ResearchTasksPanel />
  <ResearchEvidencePanel />
  </template>
</template>
