<script setup>
import { computed, ref, watch } from 'vue'
import { ElAlert, ElButton, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import { catalogFields } from '../../shared/api/catalog.js'
import FieldDiagnostics from '../../shared/catalog/FieldDiagnostics.vue'
import {statusText} from '../../shared/catalog/field-diagnostics.js'
import { appendFieldFilters,validateFieldFilters } from '../../shared/catalog/field-filters.js'
import { fieldAttributeColumns,platformCatalogColumns,fieldMetadataLabel } from '../../shared/catalog/field-metadata.js'
import FieldFilters from '../../shared/ui/FieldFilters.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import SelectField from '../../shared/ui/SelectField.vue'
import { useLatestRead } from '../../shared/state/useLatestRead.js'

const props=defineProps({scope:Object,category:String,datasets:Array,disabled:Boolean,profile:Boolean,nativeFilter:Boolean})
const dataset=defineModel('dataset',{type:String,required:true})
const q=ref(''),filters=ref({}),filterOpen=ref(false)
const filterCount=computed(()=>appendFieldFilters(new URLSearchParams(),filters.value).size)
const invalid=computed(()=>validateFieldFilters(filters.value))
const fieldColumns=computed(()=>props.profile?fieldAttributeColumns:platformCatalogColumns)
const {result:fields,error,loading,read,reset}=useLatestRead()
const cursors=ref([null]),fieldPage=ref(0)
watch([dataset,q,filters,()=>props.scope,()=>props.category],reset,{flush:'sync'})

async function load(page=0,refresh=false){
  if(props.disabled||invalid.value)return
  const cursor=cursors.value[page]
  const result=await read(signal=>catalogFields(props.scope,{
    category:props.category,datasetId:dataset.value,q:q.value.trim(),profile:props.profile,
    filters:filters.value,cursor,pageSize:25,refresh,signal
  }))
  if(!result)return
  fieldPage.value=page
  cursors.value=[...cursors.value.slice(0,page+1),result.next_cursor]
}
function locateField(id){
  // A graph link targets one field, independently of any previous platform filters.
  q.value=id
  filters.value={}
  return load()
}
defineExpose({locateField})
</script>

<template>
  <form class="form-row" @submit.prevent="load()">
    <SelectField label="Dataset" v-model="dataset" empty-label="按 Dataset 分区顺序扫描" filterable>
      <ElOption v-for="row in datasets" :key="row.id" :value="row.id" :label="row.id" />
    </SelectField>
    <label>字段 ID / 描述<ElInput v-model="q" type="search" clearable maxlength="200" placeholder="筛选目录" /></label>
    <ElButton type="primary" native-type="submit" :disabled="loading || disabled || !!invalid">查询</ElButton>
    <ElButton :disabled="loading || disabled || !!invalid" @click="load(0,true)">刷新当前分区</ElButton>
  </form>
  <OnDemandDetails v-if="profile" class="profile-filters" @toggle="filterOpen=$event"
    :label="'高级筛选'+(filterCount?'（已设置 '+filterCount+' 项）':'')+(filters.platform_filter?' · 平台原生筛选（联网）':'')">
    <FieldFilters :allow-platform="nativeFilter" v-model="filters" :disabled="loading" @clear="q='';filters={}"/>
  </OnDemandDetails>
  <div v-else class="notice">
    <FieldFilters :allow-platform="nativeFilter" v-model="filters" :disabled="loading" @clear="q='';filters={}"/>
  </div>
  <p v-if="!nativeFilter" class="muted">筛选使用本地字段快照。需要更新数据时，请刷新当前分区。</p>
  <ElAlert v-if="profile && invalid && !filterOpen" type="error" :closable="false" show-icon :title="invalid" />
  <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
  <p v-else-if="loading" class="notice" role="status">正在读取字段目录…</p>
  <p v-else-if="!fields" class="notice">选择 Dataset 查询其字段，留空则按数据集分区依次扫描。</p>
  <template v-else>
    <p v-if="fields.filter_source==='platform'" class="notice">筛选来源：BRAIN 原生查询 · {{fields.filter_cache_status}} · {{fields.filter_observed_at}}。展示元数据来自该平台筛选结果，字段定义及指纹仍来自完整目录快照。</p>
    <p v-if="fields?.filter_metadata_missing&&Object.keys(fields.filter_metadata_missing).length" class="notice warn-text" role="status">当前目录缺少已启用条件的原始元数据：<span v-for="(count,key) in fields.filter_metadata_missing" :key="key">{{key}} {{count}} 条；</span>这些字段已排除，结果不等于平台实时筛选结果。</p>
    <p class="notice">当前分区 {{ fields.partition_dataset_id || '未知' }} · 已完成 {{ fields.completed_partitions }}/{{ fields.partition_count }} · {{ fields.complete?'已到扫描末尾':'尚有未扫描范围' }} · 分区观测 {{ fields.observed_at || '未知' }} · 来源 {{ fields.cache_status || '未知' }}。跨 Dataset 总数不保证可得，也不保证全局快照同一时点。</p>
    <p v-if="fields.pyramid_multiplier_missing_count>0" class="notice warn-text">当前匹配结果中 {{fields.pyramid_multiplier_missing_count}} 个字段缺少有效的 pyramidMultiplier，可刷新当前分区核对。</p>
    <div class="scroll"><table aria-label="字段目录" :class="{'profile-field-table':profile}">
      <thead><tr>
        <th scope="col">Field ID / 描述</th>
        <th v-if="profile" scope="col">六维诊断</th>
        <th v-for="column in fieldColumns" :key="column.key" scope="col">{{column.label}}</th>
        <th v-if="profile" scope="col">语义状态<wbr>（非平台事实）</th>
      </tr></thead>
      <tbody><tr v-for="item in fields.items" :key="item.dataset_id+':'+item.id">
        <td class="wrap"><span class="mono">{{ item.id }}</span><div class="muted">{{ item.description || '无描述' }}</div></td>
        <td v-if="profile"><FieldDiagnostics :row="item" :scope="scope"/></td>
        <td v-for="column in fieldColumns" :key="column.key" :class="column.class">{{fieldMetadataLabel(item,column.key)}}</td>
        <td v-if="profile" class="wrap">{{ statusText(item.semantic_status) }}
          <p v-if="item.semantic_reason">{{item.semantic_reason}}</p>
          <OnDemandDetails v-if="item.semantic_claims?.length || item.semantic_sha256 || item.semantic_observations_status" label="字段语义依据">
            <p v-for="claim in item.semantic_claims" :key="claim.axis">{{claim.axis}} · {{claim.statement}} <span class="muted">{{claim.limitations}}</span></p>
            <div v-if="item.semantic_observations_status">观测依据 {{item.semantic_observations_status}}</div>
            <div class="mono" v-if="item.semantic_sha256">语义版本 {{item.semantic_sha256}}</div>
          </OnDemandDetails>
        </td>
      </tr></tbody></table></div>
    <p v-if="!fields.items.length" class="notice">该分区无匹配字段；后续分区可能仍有结果。</p>
    <div class="form-row">
      <ElButton :disabled="fieldPage<=0 || disabled" @click="load(fieldPage-1)">上一页</ElButton>
      <span>第 {{ fieldPage+1 }} 个分区分页</span>
      <ElButton :disabled="!fields.next_cursor || disabled" @click="load(fieldPage+1)">下一页 / 分区</ElButton>
    </div>
  </template>
</template>
