<script setup>
import { watch } from 'vue'
import { ElAlert, ElButton, ElOption } from 'element-plus'
import { statusText } from '../../shared/catalog/field-diagnostics.js'
import { datasetStructure } from '../../shared/api/catalog.js'
import SelectField from '../../shared/ui/SelectField.vue'
import ClassificationEvidence from './ClassificationEvidence.vue'
import FamilyExplorer from './FamilyExplorer.vue'
import ProfileEvidence from './ProfileEvidence.vue'
import { useLatestRead } from '../../shared/state/useLatestRead.js'

const props=defineProps({scope:Object,datasets:Array})
const dataset=defineModel('dataset',{type:String,required:true})
const emit=defineEmits(['graph','published'])
const {result:structure,error,loading,read,reset}=useLatestRead()
watch(dataset,reset)
function load(refresh=false){
  if(!dataset.value)return
  return read(signal=>datasetStructure(props.scope,{datasetId:dataset.value,refresh,signal}))
}
function published(){
  emit('published')
  load()
}
defineExpose({load})
</script>

<template>
  <div class="form-row">
    <SelectField label="Dataset" v-model="dataset" empty-label="请选择 Dataset" filterable>
      <ElOption v-for="row in datasets" :key="row.id" :value="row.id" :label="row.id" />
    </SelectField>
    <ElButton type="primary" :disabled="loading || !dataset" @click="load()">查询</ElButton>
    <ElButton :disabled="loading || !dataset" @click="load(true)">刷新当前分区</ElButton>
  </div>
  <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
  <p v-else-if="loading" class="notice" role="status">正在读取数据集画像…</p>
  <p v-else-if="!structure" class="notice">选择 Dataset 后点击查询，查看字段类型分布、语义和字段族。</p>
  <template v-else>
    <p class="notice">Dataset {{ structure.dataset?.id || dataset }} · 已遍历字段 {{ structure.scanned_field_count ?? '未知' }} · 快照 {{ structure.snapshot_sha256?.slice(0,12) || '未知' }}。存储类型统计不代表经济语义。</p>
    <div v-if="structure.storage_type_groups.length" class="profile-counts">
      <span v-for="row in structure.storage_type_groups" :key="row.type">{{ row.type || '未知类型' }} <strong>{{ row.count }}</strong></span>
    </div>
    <p v-else class="notice">Dataset 类型分布没有可展示的有效记录。</p>
    <ClassificationEvidence :scope="scope" :row="structure" :dataset="dataset"
      @graph="emit('graph',$event)" @published="published"/>
    <section class="profile-section">
      <h3>独立 Dataset 语义 · {{statusText(structure.individual_dataset_semantics?.status)}}</h3>
      <p>{{structure.dataset?.description||structure.dataset?.name||'原生描述缺失'}}</p>
      <p v-for="c in structure.individual_dataset_semantics?.claims||[]" :key="c.axis">{{c.axis}} · {{c.statement}}（{{c.limitations}}）</p>
      <ProfileEvidence :scope="scope" :target="{kind:'dataset_semantics',dataset_id:dataset,entity_id:dataset}"/>
    </section>
    <FamilyExplorer class="profile-section" :scope="scope" :dataset="dataset" :structure="structure"/>
  </template>
</template>
