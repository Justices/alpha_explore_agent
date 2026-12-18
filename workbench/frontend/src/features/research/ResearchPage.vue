<script setup>
import { ElButton } from 'element-plus'
import {ref} from 'vue'
import ResearchLaunchPanel from './ResearchLaunchPanel.vue'
import ResearchTasksPanel from './ResearchTasksPanel.vue'
import ResearchEvidencePanel from './ResearchEvidencePanel.vue'
import CampaignsPanel from './CampaignsPanel.vue'
import './research.css'

const historyKind=ref('regular')
const props = defineProps({mode:{type:String,default:'launch'}})
</script>
<template>
  <template v-if="props.mode==='launch'">
    <ResearchLaunchPanel />
  </template>
  <template v-else-if="props.mode==='history'">
    <p class="notice"><RouterLink to="/tasks">返回研究任务</RouterLink> · 独立查询历史研究证据。</p>
    <nav class="domain-tabs" aria-label="历史证据类型"><ElButton text :aria-current="historyKind==='regular'?'page':undefined" @click="historyKind='regular'">Regular</ElButton><ElButton text :aria-current="historyKind==='native'?'page':undefined" @click="historyKind='native'">Super / Optimization</ElButton></nav>
    <CampaignsPanel v-if="historyKind==='regular'" />
    <ResearchEvidencePanel v-else />
  </template>
  <template v-else>
    <ResearchTasksPanel />
  </template>
</template>
