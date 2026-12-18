<script setup>
import { ref, watch } from 'vue'
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import { categoryStructure } from '../../shared/api/catalog.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import ClassificationEvidence from './ClassificationEvidence.vue'
import ProfileEvidence from './ProfileEvidence.vue'
import ScopeDatasetTaxonomy from './ScopeDatasetTaxonomy.vue'
import { useLatestRead } from '../../shared/state/useLatestRead.js'

const props=defineProps({scope:Object,category:String})
const emit=defineEmits(['select','graph','published'])
const query=ref(''),pageSize=ref(20)
const {result:structure,error,loading,read,reset}=useLatestRead()
watch(query,reset)
function load(page=1,refresh=false){
  return read(signal=>categoryStructure(props.scope,{
    category:props.category,page,pageSize:pageSize.value,q:query.value.trim(),refresh,signal
  }))
}
function reload(){return load(structure.value?.page||1)}
function published(){
  emit('published')
  reload()
}
</script>

<template>
  <form class="form-row" @submit.prevent="load()">
    <label>Category / Dataset 搜索<ElInput v-model="query" type="search" clearable maxlength="200" placeholder="搜索 Category 或成员 Dataset" /></label>
    <ElButton type="primary" native-type="submit" :disabled="loading">查询</ElButton>
    <ElButton :disabled="loading" @click="load(1,true)">刷新当前分区</ElButton>
  </form>
  <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
  <p v-else-if="loading" class="notice" role="status">正在读取分类概览…</p>
  <p v-else-if="!structure" class="notice">点击查询查看{{ category ? '该类别下的数据集和研究分类' : '各类别分布、分类覆盖率和未归属的数据集' }}。</p>
  <template v-else>
    <div class="profile-counts">
      <span>平台 Category <strong>{{ structure.category_count ?? '未知' }}</strong></span>
      <span>唯一 Dataset <strong>{{ structure.unique_dataset_count ?? '未知' }}</strong></span>
      <span>平台未归属 <strong>{{ structure.uncategorized_count ?? '未知' }}</strong></span>
    </div>
    <ScopeDatasetTaxonomy v-if="!category" :scope="scope"
      :summary="structure.scope_dataset_taxonomy" :uncategorized="structure.uncategorized_count"
      @reload="reload" @select="emit('select',$event)" />
    <ProfileEvidence v-if="!category" :scope="scope" :target="{kind:'scope_dataset_taxonomy'}" @published="published"/>
    <p v-if="!category" class="notice">
      <RouterLink :to="{name:'data-profile-build',query:{...scope,target:'scope'}}">构建全范围 Dataset 分类</RouterLink>
      · 选择具体 Category 可查看该类别的独立分类。
    </p>
    <div class="cards">
      <article v-for="row in structure.items" :key="row.id" class="card">
        <h3>{{ row.name || row.id }}</h3>
        <p>Dataset {{ row.dataset_count ?? '未知' }} · 平台报告字段总和 {{ row.reported_field_count_sum ?? '未知' }}</p>
        <OnDemandDetails v-if="category" :label="'归属数据集（当前页 ' + (row.datasets?.length || 0) + '）'">
          <p v-for="item in row.datasets || []" :key="item.id">
            <ElButton link type="primary" @click="emit('select',item.id)">{{ item.id }}</ElButton> · {{ item.name || '未知' }}
          </p>
        </OnDemandDetails>
        <ClassificationEvidence :scope="scope" :row="row" @graph="emit('graph',$event)" @published="published"/>
      </article>
    </div>
    <p v-if="!structure.items.length" class="notice">无匹配 Category，或暂无已核验归属。</p>
    <PaginationControls :result="structure" :page-size="pageSize" :busy="loading" :sizes="[20,50,100]"
      @page="load($event)" @size="pageSize=$event;load()" />
  </template>
</template>
