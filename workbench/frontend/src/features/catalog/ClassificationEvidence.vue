<script setup>
import { computed } from 'vue'
import { ElButton } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import ProfileEvidence from './ProfileEvidence.vue'

const props=defineProps({scope:Object,row:Object,dataset:String})
const emit=defineEmits(['graph','published'])
const target=computed(()=>props.dataset
  ? {kind:'dataset_taxonomy',dataset_id:props.dataset}
  : {kind:'category_taxonomy',category_id:props.row.id})
const buildLink=computed(()=>({name:'data-profile-build',query:{
  ...props.scope,...(props.dataset?{dataset:props.dataset}:{category:props.row.id})
}}))
function classificationDetail(row){
  const {taxonomy_status,taxonomy_sha256,research_classification,semantic_status,semantic_profile}=row
  return JSON.stringify({taxonomy_status,taxonomy_sha256,research_classification,semantic_status,semantic_profile},null,2)
}
</script>
<template>
  <OnDemandDetails :label="dataset?'Dataset 研究分类 / 语义画像':'研究分类 / 语义画像'">
    <pre class="detail">{{ classificationDetail(row) }}</pre>
  </OnDemandDetails>
  <ProfileEvidence :scope="scope" :target="target" @published="emit('published')"/>
  <div class="actions">
    <ElButton @click="emit('graph',dataset?{datasetId:dataset}:{categoryId:row.id})">分类关系图</ElButton>
    <RouterLink :to="buildLink">前往归类与画像构建</RouterLink>
  </div>
</template>
