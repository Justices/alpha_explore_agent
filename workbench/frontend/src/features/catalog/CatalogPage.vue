<script setup>
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { catalogSettings, catalogDatasetPage, catalogFields, categoryStructure, datasetStructure, prepareFieldCatalog } from '../../shared/api/catalog.js'
import { classificationGraph, refreshTaxonomy } from '../../shared/api/data-intelligence.js'
import CognitionLaunchPanel from '../cognition/CognitionLaunchPanel.vue'
import { exactScope } from '../../shared/catalog/scope.js'
import FieldFilters from '../../shared/ui/FieldFilters.vue'
import {validateFieldFilters} from '../../shared/catalog/field-filters.js'
import {fieldMetadataColumns,fieldMetadataLabel} from '../../shared/catalog/field-metadata.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import './catalog.css'

const props=defineProps({area:{type:String,default:'platform'},initialTab:{type:String,default:''}})
const isCognition=computed(()=>props.area==='cognition')
const route=useRoute(),router=useRouter()
const queryText=key=>typeof route.query[key]==='string'?route.query[key]:''
const initialScope={region:queryText('region'),delay:queryText('delay'),universe:queryText('universe')}
let initialDataset=isCognition.value?queryText('dataset'):''
const store=useWorkbenchStore()
const scope=ref({region:'',delay:'',universe:''})
const settings=ref(null),catalog=ref(null)
const category=ref(''),dataset=ref(''),q=ref(''),fieldFilters=ref({})
const fieldType=computed({get:()=>fieldFilters.value.field_type||'',set:value=>{fieldFilters.value={...fieldFilters.value,field_type:value}}})
const tab=ref(props.initialTab||(isCognition.value?'categories':'fields'))
const fields=ref(null),structure=ref(null)
const categoryPage=ref(1),categoryPageSize=ref(20),categoryQuery=ref('')
const settingsError=ref(''),catalogError=ref(''),contentError=ref('')
const settingsLoading=ref(false),catalogLoading=ref(false),contentLoading=ref(false)
const cursors=ref([null]),fieldPage=ref(0)
const graph=ref(null),graphTarget=ref(null),graphError=ref(''),graphLoading=ref(false),graphPages=ref([0]),graphPage=ref(0),graphVersion=ref(null),graphAxis=ref(''),graphEdgeFilter=ref('all'),graphAxisOptions=ref([])
const cognitionTarget=ref(null),cognitionExpected=ref(null),cognitionNotice=ref(''),taxonomyNotice=ref(''),taxonomyBusy=ref(false)
const preparingDataset=ref(''),prepareNotice=ref(''),prepareError=ref('')
const graphAxes=computed(()=>graphAxisOptions.value)
const graphNodeLabels=computed(()=>Object.fromEntries((graph.value?.nodes||[]).map(node=>[node.id,node.label])))
const visibleGraphEdges=computed(()=>{
  const edges=graph.value?.edges||[]
  if(graphEdgeFilter.value==='proposed')return edges.filter(edge=>edge.status==='PROPOSED')
  if(graphEdgeFilter.value!=='all')return edges.filter(edge=>edge.type===graphEdgeFilter.value)
  return edges
})
const graphTitle=computed(()=>graphTarget.value?.datasetId?'Dataset '+graphTarget.value.datasetId+' 分类图谱':'Category '+(graphTarget.value?.categoryId||'')+' 分类图谱')
let settingsController=null,catalogController=null,contentController=null,graphController=null,graphGen=0
let settingsGen=0,catalogGen=0,contentGen=0
const ready=computed(()=>exactScope(scope.value,settings.value?.scopes))
const scopeParams=computed(()=>({region:scope.value.region,delay:scope.value.delay,universe:scope.value.universe}))
const rawCategories=computed(()=>catalog.value?.categories || [])
const datasetRows=computed(()=>catalog.value?.complete?catalog.value.items:[])
const datasetOptionCache=new Map()
const datasetOptions=computed(()=>{
  const rows=[...datasetRows.value]
  if(dataset.value&&!rows.some(row=>row.id===dataset.value)){
    const selected=datasetOptionCache.get(dataset.value)||catalog.value?.datasets?.find(row=>row.id===dataset.value)
    if(selected)rows.unshift(selected)
  }
  return rows
})
const datasetQuery=ref(''),datasetFilter=ref(''),datasetSize=ref(20),datasetDirection=ref('asc'),datasetPage=ref(1)
function goDatasetPage(page){return loadDatasets(false,page)}
function searchDatasets(){datasetFilter.value=datasetQuery.value.trim();return goDatasetPage(1)}
function resizeDatasets(size){datasetSize.value=size;return goDatasetPage(1)}
function orderDatasets(direction){datasetDirection.value=direction;return goDatasetPage(1)}
const sourceNote=computed(()=>catalog.value
  ? 'Dataset 目录来源 ' + (catalog.value.cache_status || '未知') + ' · 观测 ' + (catalog.value.observed_at || '未知') +
      (catalog.value.complete ? ' · 完整' : ' · 部分/缺失：' + (catalog.value.missing_universes || []).join('、'))
  : 'Dataset 目录未读取，不能视为无数据。')
function clearGraph(){
  graphGen++;graphController?.abort();graph.value=null;graphTarget.value=null;graphError.value='';graphLoading.value=false
  graphPages.value=[0];graphPage.value=0;graphVersion.value=null;graphAxis.value='';graphEdgeFilter.value='all';graphAxisOptions.value=[]
}
function clearContent(){
  contentGen++;contentController?.abort()
  fields.value=null;structure.value=null;contentError.value=''
  cursors.value=[null];fieldPage.value=0;contentLoading.value=false
}
async function loadSettings(refresh=false){
  const generation=++settingsGen
  settingsController?.abort();settingsController=new AbortController()
  settingsLoading.value=true;settingsError.value=''
  try {
    const data=await catalogSettings({refresh,signal:settingsController.signal})
    if(generation===settingsGen) {
      settings.value=data
      if(!exactScope(scope.value,data.scopes)) {
        if(initialDataset && exactScope(initialScope,data.scopes))scope.value={...initialScope}
        else {initialDataset='';scope.value={region:'',delay:'',universe:''}}
      }
    }
  } catch(e){
    if(generation===settingsGen && e.name!=='AbortError'){settings.value=null;settingsError.value=e.message}
  } finally{if(generation===settingsGen)settingsLoading.value=false}
}
async function loadDatasets(refresh=false,page=datasetPage.value){
  datasetPage.value=page
  const generation=++catalogGen
  catalogController?.abort();catalogController=new AbortController()
  catalog.value=null;catalogError.value='';catalogLoading.value=false
  if(!ready.value) return
  catalogLoading.value=true
  try {
    const data=await catalogDatasetPage(scopeParams.value,{category:category.value,refresh,signal:catalogController.signal,page,pageSize:datasetSize.value,q:datasetFilter.value,direction:datasetDirection.value})
    if(generation===catalogGen) {
      catalog.value=data;datasetPage.value=data.page
      for(const row of data.items||[])datasetOptionCache.set(row.id,row)
      if(dataset.value && !data.datasets.some(row=>row.id===dataset.value)) dataset.value=''
      if(initialDataset && data.complete===true){
        const target=initialDataset;initialDataset=''
        if(data.datasets.some(row=>row.id===target)){
          dataset.value=target;tab.value='dataset';await nextTick();await loadContent()
        }else contentError.value='跳转 Dataset 不在当前有效目录内，请重新选择。'
      }
    }
  } catch(e){if(generation===catalogGen && e.name!=='AbortError')catalogError.value=e.message}
  finally{if(generation===catalogGen)catalogLoading.value=false}
}
watch([scope,category],()=>{
  clearContent();clearGraph();datasetOptionCache.clear();cognitionTarget.value=null;cognitionExpected.value=null
  dataset.value=''
  if(!ready.value)category.value=''
  datasetQuery.value='';datasetFilter.value='';datasetPage.value=1;categoryPage.value=1;categoryQuery.value=''
  loadDatasets(false,1)
})
watch([dataset,q,fieldFilters,tab], clearContent)
watch(()=>store.credentials?.configured, enabled=>{
  if(enabled)loadSettings()
  else {settingsGen++;catalogGen++;contentGen++;settingsController?.abort();catalogController?.abort();contentController?.abort();settings.value=null;catalog.value=null;clearContent();clearGraph();cognitionTarget.value=null;cognitionExpected.value=null}
})
function switchScope(value){initialDataset='';scope.value=value;category.value='';dataset.value='';prepareNotice.value='';prepareError.value=''}
async function prepareDatasetFields(datasetId){
  if(!ready.value||!datasetId||preparingDataset.value)return
  if(!window.confirm('为 '+datasetId+' 准备当前 Region / Delay / Universe 的字段目录？只读取元数据，不调用模型、不发起 Simulation。'))return
  preparingDataset.value=datasetId;prepareNotice.value='';prepareError.value=''
  try{
    const result=await prepareFieldCatalog(scopeParams.value,datasetId)
    prepareNotice.value='字段目录准备请求已受理：'+(result.status||'已返回')+'。请重新读取字段分区以查看结果。'
  }catch(e){prepareError.value=e.message}
  finally{preparingDataset.value=''}
}
async function loadContent({ refresh = false, cursor = null, page = 0 } = {}){
  if(!ready.value || !store.credentials?.configured) return
  if(catalogError.value || catalog.value?.complete!==true) {
    contentError.value='平台 Dataset 目录尚未完整读取，不应将不完整目录用于查询';return
  }
  const generation=++contentGen
  contentController?.abort();contentController=new AbortController()
  contentLoading.value=true;contentError.value=''
  try {
    let result
    if(tab.value==='fields'){
      result=await catalogFields(scopeParams.value,{
        category:category.value,datasetId:dataset.value,q:q.value.trim(),
        filters:{...fieldFilters.value},cursor,pageSize:25,refresh,signal:contentController.signal
      })
    } else if(tab.value==='categories') {
      result=await categoryStructure(scopeParams.value,{
        category:category.value,refresh,signal:contentController.signal,
        page:categoryPage.value,pageSize:categoryPageSize.value,q:categoryQuery.value,direction:'asc'
      })
    } else if(tab.value==='dataset') {
      result=await datasetStructure(scopeParams.value,{
        datasetId:dataset.value,refresh,signal:contentController.signal
      })
    } else return
    if(generation!==contentGen)return
    if(tab.value==='fields') {
      fields.value=result;fieldPage.value=page
      cursors.value=[...cursors.value.slice(0,page),cursor]
      if(result.next_cursor) cursors.value[page+1]=result.next_cursor
    } else {structure.value=result;if(tab.value==='categories')categoryPage.value=result.page}
  }catch(e){if(generation===contentGen && e.name!=='AbortError'){contentError.value=e.message;fields.value=null;structure.value=null}}
  finally{if(generation===contentGen)contentLoading.value=false}
}
function nextFields(){
  if(fields.value?.next_cursor && !contentLoading.value) loadContent({cursor:fields.value.next_cursor,page:fieldPage.value+1})
}
function previousFields(){
  if(fieldPage.value>0 && !contentLoading.value) loadContent({cursor:cursors.value[fieldPage.value-1],page:fieldPage.value-1})
}
function refreshContent(){
  clearContent()
  if(tab.value==='categories')categoryPage.value=1
  loadContent({refresh:true})
}
function changeCategoryPage(page){
  if(contentLoading.value||!Number.isInteger(page)||page<1||page>(structure.value?.total_pages||1))return
  categoryPage.value=page;loadContent()
}
function changeCategoryPageSize(size){
  if(contentLoading.value)return
  categoryPageSize.value=size;categoryPage.value=1;loadContent()
}
async function chooseDataset(id){
  if(!ready.value||catalog.value?.complete!==true||!datasets.value.some(row=>row.id===id))return
  if(!isCognition.value){await router.push({name:'data-intelligence',query:{...scopeParams.value,dataset:id}});return}
  dataset.value=id;tab.value='dataset';await nextTick();clearContent();await loadContent()
}

async function loadGraph(offset=0,version=null,page=0){
  if(!ready.value||!store.credentials?.configured||!graphTarget.value)return
  const generation=++graphGen
  graphController?.abort();graphController=new AbortController()
  graphLoading.value=true;graphError.value=''
  try{
    const result=await classificationGraph(scopeParams.value,{
      ...graphTarget.value,axis:graphAxis.value,offset,version,limit:12,signal:graphController.signal
    })
    if(generation===graphGen){
      graph.value=result;graphVersion.value=result.version;graphPage.value=page
      if(!graphAxis.value)graphAxisOptions.value=[...new Set([...graphAxisOptions.value,...result.nodes.map(node=>node.axis).filter(Boolean)])].sort()
      graphPages.value=[...graphPages.value.slice(0,page),offset]
    }
  }catch(e){if(generation===graphGen&&e.name!=='AbortError'){graph.value=null;graphError.value=e.message}}
  finally{if(generation===graphGen)graphLoading.value=false}
}
function openGraph(target){
  if(!ready.value||!store.credentials?.configured)return
  if(Boolean(target.datasetId)===Boolean(target.categoryId))return
  graph.value=null;graphError.value='';graphTarget.value=target;graphPages.value=[0];graphPage.value=0
  graphVersion.value=null;graphAxis.value='';graphEdgeFilter.value='all'
  loadGraph()
}
function closeGraph(){clearGraph()}
function nextGraph(){
  if(graph.value?.next_offset===null||graph.value?.next_offset===undefined||graphLoading.value)return
  const next=graph.value.next_offset,page=graphPage.value+1
  graphPages.value=[...graphPages.value.slice(0,page),next]
  loadGraph(next,graphVersion.value,page)
}
function previousGraph(){
  if(graphPage.value<=0||graphLoading.value)return
  loadGraph(graphPages.value[graphPage.value-1],graphVersion.value,graphPage.value-1)
}
function setGraphAxis(value){
  graphAxis.value=value;graphPages.value=[0];graphPage.value=0;graphVersion.value=null
  loadGraph(0,null,0)
}
function graphLabel(id){return graphNodeLabels.value[id]||id}
function fieldProfileDetail(row){
  return JSON.stringify({profile_status:row.profile_status,profile_scope:row.profile_scope,profile_observed_at:row.profile_observed_at,semantic_status:row.semantic_status,semantic_claims:row.semantic_claims,semantic_observations_status:row.semantic_observations_status,semantic_sha256:row.semantic_sha256,diagnostics:row.diagnostics},null,2)
}
function classificationDetail(row){
  return JSON.stringify({taxonomy_status:row.taxonomy_status,taxonomy_sha256:row.taxonomy_sha256,research_classification:row.research_classification,semantic_status:row.semantic_status,semantic_profile:row.semantic_profile},null,2)
}
async function drillGraph(edge){
  if(edge.type!=='PLATFORM_CONTAINS'||!graph.value)return
  const node=graph.value.nodes.find(item=>item.id===edge.target)
  if(!node)return
  if(graphTarget.value?.categoryId){
    const id=String(node.label)
    if(!datasets.value.some(row=>row.id===id))return
    dataset.value=id;tab.value='dataset'
    await nextTick()
    await loadContent()
    openGraph({datasetId:id})
  }else if(graphTarget.value?.datasetId){
    dataset.value=graphTarget.value.datasetId;tab.value='fields';q.value=String(node.label);fieldType.value=''
    await nextTick()
    await loadContent()
  }
}
function openCognition(target,expected=null){
  if(!ready.value||!store.credentials?.configured||cognitionTarget.value)return
  cognitionTarget.value=target;cognitionExpected.value=expected||null;cognitionNotice.value=''
}
async function cognitionStarted(result){
  cognitionNotice.value='认知任务已受理：'+result.task_id+'。任务状态、停止与恢复请在任务运行中心核对。'
  cognitionTarget.value=null;cognitionExpected.value=null
  clearGraph();await loadContent()
}
async function refreshCurrentTaxonomy(target,expected){
  if(taxonomyBusy.value||!expected||!ready.value)return
  if(!window.confirm('使用现有分类规则按当前平台目录增量更新？该操作不调用模型、不提交 Simulation。'))return
  taxonomyBusy.value=true;taxonomyNotice.value=''
  try{
    const result=await refreshTaxonomy(scopeParams.value,target,expected)
    taxonomyNotice.value='分类版本更新：'+result.status+' · 复用 '+(result.reused??0)+' · 重新分类 '+(result.classified??0)+' · 删除 '+(result.removed??0)+' · 新增 '+(result.added??0)+' · 历史证据 '+(result.prior_evidence_status||'未提供')
    clearGraph();await loadContent()
  }catch(e){taxonomyNotice.value=e.message}
  finally{taxonomyBusy.value=false}
}

onMounted(()=>{if(store.credentials?.configured)loadSettings()})
onUnmounted(()=>{settingsGen++;catalogGen++;contentGen++;graphGen++;settingsController?.abort();catalogController?.abort();contentController?.abort();graphController?.abort()})
const datasetColumns=[{"key":"c0","label":"Dataset","required":true,"class":"mono"},{"key":"c1","label":"类别"},{"key":"c2","label":"所属 Universe"},{"key":"c3","label":"字段数（平台报告）"},{"key":"c4","label":"操作","required":true}]
</script>
<template>
  <StatePanel title="平台目录 · Region / Delay / Universe" :error="''" :empty="false">
    <p class="notice">目录为 BRAIN 实际平台事实（可能使用账号绑定的有效本地快照）。D0 可用于目录浏览，但不意味着 Regular 研究允许 D0。平台目录与推断研究语义严格分列。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">请先在“系统管理”中配置 BRAIN 凭证；目录不可用时不会显示伪造示例。</p>
    <p v-if="settingsError" class="notice error" role="alert">平台范围读取失败：{{ settingsError }}</p>
    <p v-if="settingsLoading" class="notice">正在读取平台设置…</p>
    <div class="catalog-actions">
      <button type="button" :disabled="settingsLoading || !store.credentials?.configured" @click="loadSettings(true)">刷新平台设置</button>
      <span class="muted">来源 {{ settings?.cache_status || '未知' }} · 观测 {{ settings?.observed_at || '未知' }}</span>
    </div>
    <ScopePicker :model-value="scope" :scopes="settings?.scopes || []" :disabled="!store.credentials?.configured || settingsLoading" @update:model-value="switchScope" />
    <p v-if="!ready" class="notice">请选择完整有效的 Region / Delay / Universe，才能读取对应目录。</p>
  </StatePanel>

  <StatePanel :title="isCognition?'认知目标范围':'Dataset / Category 目录'" :error="''" :empty="false">
    <div v-if="ready" class="catalog-actions">
      <label>Category（可选）
        <select v-model="category" :disabled="catalogLoading">
          <option value="">全部原生 Category</option>
          <option v-for="row in rawCategories" :key="row.id" :value="row.id">{{ row.name || row.id }}</option>
        </select>
      </label>
      <button type="button" :disabled="catalogLoading" @click="loadDatasets(true)">刷新 Dataset 目录</button>
    </div>
    <p v-if="catalogError" class="notice error" role="alert">{{ catalogError }}</p>
    <p v-if="catalogLoading" class="notice">正在读取 Dataset 目录…</p>
    <p class="notice">{{ sourceNote }}</p>
    <p v-if="cognitionNotice" class="notice" role="status">{{ cognitionNotice }}</p>
    <p v-if="taxonomyNotice" class="notice" role="status">{{ taxonomyNotice }}</p>
    <p v-if="prepareNotice" class="notice" role="status">{{ prepareNotice }}</p>
    <p v-if="prepareError" class="notice error" role="alert">{{ prepareError }}</p>
    <FilterBar v-if="!isCognition && ready" v-model:query="datasetQuery" :direction="datasetDirection" :busy="catalogLoading" placeholder="Dataset ID / 名称 / Category" sort-label="Dataset ID" @search="searchDatasets" @order="orderDatasets" @refresh="loadDatasets(false)" />
    <DataTable v-if="!isCognition && catalog?.complete && datasetRows.length" :columns="datasetColumns" :rows="datasetRows" row-key="id" layout-key="datasets" label="Dataset 目录">
      <template #cell-c0="{row}">{{ row.id }} · {{ row.name || '未知' }}</template>
      <template #cell-c1="{row}">{{ row.categories?.join('、') || '未知' }}</template>
      <template #cell-c2="{row}">{{ row.universes?.join('、') || '未知' }}</template>
      <template #cell-c3="{row}">{{ row.field_count ?? '未报告' }}</template>
      <template #cell-c4="{row}"><div class="actions"><button type="button" @click="chooseDataset(row.id)">查看画像</button><button type="button" :disabled="preparingDataset!==''" @click="prepareDatasetFields(row.id)">{{ preparingDataset===row.id?'准备中…':'准备字段目录' }}</button></div></template>
    </DataTable>
    <p v-else-if="catalog?.complete && !datasets.length" class="notice">平台返回了完整但无匹配的数据集目录。</p>
    <p v-else-if="!isCognition && catalog?.complete && !datasetRows.length" class="notice">当前搜索无匹配 Dataset。</p>
    <PaginationControls v-if="!isCognition && catalog?.complete" :result="catalog" :page-size="datasetSize" :busy="catalogLoading" @page="goDatasetPage" @size="resizeDatasets" />
  </StatePanel>

  <StatePanel :title="isCognition?'画像与分类查询':'平台字段浏览'" :error="''" :empty="false">
    <div v-if="isCognition" class="catalog-tabs">
      <button v-for="[id,label] in [['fields','字段目录'],['categories','Category 分布'],['dataset','Dataset 类型画像']]"
        :key="id" type="button" :class="{primary:tab===id}" @click="tab=id">{{ label }}</button>
    </div>
    <div v-if="ready" class="catalog-actions">
      <label v-if="tab!=='categories'">Dataset
        <select v-model="dataset">
          <option value="">{{ tab==='fields'?'按 Dataset 分区顺序扫描':'请选择 Dataset' }}</option>
          <option v-for="row in datasetOptions" :key="row.id" :value="row.id">{{ row.id }}</option>
        </select>
      </label>
      <label v-if="tab==='fields'">字段 ID / 描述<input v-model="q" type="search" maxlength="200" placeholder="筛选目录" /></label>
      <label v-if="tab==='categories'">Category / Dataset 搜索<input v-model="categoryQuery" type="search" maxlength="200" placeholder="搜索 Category 或成员 Dataset" /></label>
      <button :disabled="contentLoading || !catalog?.complete || (tab==='dataset' && !dataset)" @click="loadContent()">查询</button>
      <button :disabled="contentLoading || !catalog?.complete || (tab==='dataset' && !dataset)" @click="refreshContent">刷新当前分区</button>
    </div>
    <div v-if="ready&&tab==='fields'" class="notice"><FieldFilters allow-platform v-model="fieldFilters" :disabled="contentLoading" @clear="q='';fieldFilters={}"/></div>
    <p v-if="contentError" class="notice error" role="alert">{{ contentError }}</p>
    <p v-if="contentLoading" class="notice">正在读取目录分区及可选画像…</p>
    <template v-if="tab==='fields' && fields">
      <p v-if="fields.filter_source==='platform'" class="notice">筛选来源：BRAIN 原生查询 · {{fields.filter_cache_status}} · {{fields.filter_observed_at}}。展示元数据来自该平台筛选结果，字段定义及指纹仍来自完整目录快照。</p>
      <p v-if="fields?.filter_metadata_missing&&Object.keys(fields.filter_metadata_missing).length" class="notice warn-text" role="status">当前目录缺少已启用条件的原始元数据：<span v-for="(count,key) in fields.filter_metadata_missing" :key="key">{{key}} {{count}} 条；</span>这些字段已排除，结果不等于平台实时筛选结果。</p>
      <p class="notice">当前分区 {{ fields.partition_dataset_id || '未知' }} · 已完成 {{ fields.completed_partitions }}/{{ fields.partition_count }} · {{ fields.complete?'已到扫描末尾':'尚有未扫描范围' }} · 分区观测 {{ fields.observed_at || '未知' }} · 来源 {{ fields.cache_status || '未知' }}。跨 Dataset 总数不保证可得，也不保证全局快照同一时点。</p>
      <p v-if="fields.pyramid_multiplier_missing_count>0" class="notice warn-text">当前匹配结果中 {{fields.pyramid_multiplier_missing_count}} 个字段缺少有效的 pyramidMultiplier，可刷新当前分区核对。</p>
      <div class="scroll"><table><thead><tr><th>Field ID / 描述</th><th v-for="column in fieldMetadataColumns" :key="column.key" scope="col">{{column.label}}</th><th>字段定义指纹</th><th v-if="isCognition">语义状态（非平台事实）</th></tr></thead>
        <tbody><tr v-for="item in fields.items" :key="item.dataset_id+':'+item.id">
          <td class="wrap"><span class="mono">{{ item.id }}</span><div class="muted">{{ item.description || '无描述' }}</div></td>
          <td v-for="column in fieldMetadataColumns" :key="column.key" :class="column.class">{{fieldMetadataLabel(item,column.key)}}</td><td class="mono">{{ item.definition_sha256?.slice(0,12) || '未提供' }}</td>
          <td v-if="isCognition">{{ item.semantic_status || item.profile_status || '未核验' }}
            <details><summary>字段画像 / 六维诊断</summary><pre class="detail">{{ fieldProfileDetail(item) }}</pre></details>
          </td>
        </tr></tbody></table></div>
      <p v-if="!fields.items.length" class="notice">该分区无匹配字段；后续分区可能仍有结果。</p>
      <div class="catalog-actions">
        <button :disabled="fieldPage<=0 || contentLoading" @click="previousFields">上一页</button>
        <span>第 {{ fieldPage+1 }} 个分区分页</span>
        <button :disabled="!fields.next_cursor || contentLoading" @click="nextFields">下一页 / 分区</button>
      </div>
    
    
</template>
    <template v-else-if="tab==='categories' && structure">
      <p class="notice">平台 Category {{ structure.category_count ?? '未知' }} · 唯一 Dataset {{ structure.unique_dataset_count ?? '未知' }} · 未分类 {{ structure.uncategorized_count ?? '未知' }}；原生归属不代表经济研究分类。</p>
      <p v-if="!category" class="notice">选择一个具体 Category 并重新查询后，才会读取该类别的当前知识版本并启用独立数据认知与增量更新。</p>
      <div class="cards"><article v-for="row in structure.items" :key="row.id" class="card">
        <h3>{{ row.name || row.id }}</h3><p>Dataset {{ row.dataset_count ?? '未知' }} · 平台报告字段总和 {{ row.reported_field_count_sum ?? '未知' }}</p>
        <details v-if="category"><summary>归属数据集（当前页 {{ row.datasets?.length || 0 }}）</summary><p v-for="item in row.datasets || []" :key="item.id">{{ item.id }} · {{ item.name || '未知' }}</p></details>
        <details><summary>研究分类 / 语义画像</summary><pre class="detail">{{ classificationDetail(row) }}</pre></details>
        <div class="actions"><button type="button" @click="openGraph({categoryId:row.id})">分类关系图</button><button v-if="category===row.id" type="button" :disabled="taxonomyBusy||Boolean(cognitionTarget)||row.taxonomy_status==='UNAVAILABLE'" @click="openCognition({category_id:row.id},row.taxonomy_sha256)">启动数据认知 / 分类发布</button><button v-if="category===row.id && row.taxonomy_status==='STALE' && row.taxonomy_sha256" type="button" :disabled="taxonomyBusy" @click="refreshCurrentTaxonomy({category_id:row.id},row.taxonomy_sha256)">增量更新分类</button></div>
      </article></div>
      <p v-if="!structure.items.length" class="notice">无匹配 Category，或暂无已核验归属。</p>
      <PaginationControls :result="structure" :page-size="categoryPageSize" :busy="contentLoading" :sizes="[20,50,100]" @page="changeCategoryPage" @size="changeCategoryPageSize" />
    </template>
    <template v-else-if="tab==='dataset' && structure">
      <p class="notice">Dataset {{ structure.dataset?.id || dataset }} · 已遍历字段 {{ structure.scanned_field_count ?? '未知' }} · 快照 {{ structure.snapshot_sha256?.slice(0,12) || '未知' }}。存储类型统计不是经济语义分析。</p>
      <div class="catalog-types">
        <div v-for="row in structure.storage_type_groups || []" :key="row.type" class="catalog-type">
          <strong>{{ row.type || '未知类型' }}</strong><span>{{ row.count }}</span>
        </div>
      </div>
      <p v-if="!structure.storage_type_groups?.length" class="notice">Dataset 类型分布没有可展示的有效记录。</p>
      <details><summary>Dataset 研究分类 / 语义画像</summary><pre class="detail">{{ classificationDetail(structure) }}</pre></details>
      <div class="catalog-actions"><button type="button" @click="openGraph({datasetId:structure.dataset?.id||dataset})">分类关系图</button><button type="button" :disabled="Boolean(cognitionTarget)||structure.taxonomy_status==='UNAVAILABLE'" @click="openCognition({dataset_id:structure.dataset?.id||dataset},structure.taxonomy_sha256)">启动数据认知 / 分类发布</button><button v-if="structure.taxonomy_status==='STALE' && structure.taxonomy_sha256" type="button" :disabled="taxonomyBusy" @click="refreshCurrentTaxonomy({dataset_id:structure.dataset?.id||dataset},structure.taxonomy_sha256)">增量更新分类</button></div>
    </template>
    <p v-else-if="!contentLoading && !structure && !fields" class="notice">选择查询维度后读取对应目录或知识结构，不会主动发起 Alpha Simulation。</p>
  </StatePanel>
  <CognitionLaunchPanel v-if="isCognition && cognitionTarget" :key="['data',scope.region,scope.delay,scope.universe,cognitionTarget.dataset_id||cognitionTarget.category_id,cognitionExpected||'none'].join(':')" :scope="scopeParams" :target="cognitionTarget" workflow="data_cognition" :expected="cognitionExpected" @started="cognitionStarted" @cancel="cognitionTarget=null" />
  <StatePanel v-if="isCognition && graphTarget" :title="graphTitle" :error="''" :loading="graphLoading" :empty="false">
    <p class="notice">平台归属边是平台事实；CLASSIFIED_AS 是研究分类推断；PROPOSED 关系是假设，不代表相关性、领先滞后或因果实证。成员 {{ graph?.member_count ?? '未知' }} · 分类状态 {{ graph?.taxonomy_status || '未知' }} · Catalog SHA {{ graph?.catalog_sha256 || '未知' }} · Taxonomy SHA {{ graph?.taxonomy_sha256 || '未发布' }} · 关系假设 {{ graph?.proposed_relationship_count ?? 0 }} · 被截断分类边 {{ graph?.omitted_classification_edges ?? '未知' }}。</p>
    <p v-if="graphError" class="notice error" role="alert">{{ graphError }}</p>
    <div class="catalog-actions">
      <label>分类轴
        <select :value="graphAxis" :disabled="graphLoading" @change="setGraphAxis($event.target.value)">
          <option value="">全部分类轴</option><option v-for="axis in graphAxes" :key="axis" :value="axis">{{ axis }}</option>
        </select>
      </label>
      <label>关系类型
        <select v-model="graphEdgeFilter" :disabled="graphLoading">
          <option value="all">全部关系</option><option value="PLATFORM_CONTAINS">平台归属</option>
          <option value="CLASSIFIED_AS">研究分类</option><option value="proposed">关系假设</option>
        </select>
      </label>
      <button type="button" :disabled="graphLoading" @click="loadGraph(0,null,0)">重新读取第一页</button>
      <button type="button" :disabled="graphLoading" @click="closeGraph">关闭图谱</button>
    </div>
    <div v-if="graph" class="scroll">
      <table><thead><tr><th>来源节点</th><th>关系</th><th>目标节点</th><th>证据类型</th><th>证据 SHA-256</th><th>规则</th><th>关系说明 / 局限</th><th>操作</th></tr></thead>
        <tbody><tr v-for="(edge,index) in visibleGraphEdges" :key="edge.source+edge.type+edge.target+index">
          <td>{{ graphLabel(edge.source) }}</td><td>{{ edge.type }}<div v-if="edge.status==='PROPOSED'" class="muted">待验证假设</div></td>
          <td>{{ graphLabel(edge.target) }}</td><td>{{ edge.evidence_kind || '未知' }}</td><td class="mono">{{ edge.sha256 || '—' }}</td>
          <td>{{ edge.rule_ids?.join('、') || '—' }}</td>
          <td>{{ [edge.mechanism,edge.verification_question,edge.limitations].filter(Boolean).join(' · ') || '—' }}</td>
          <td><button v-if="edge.type==='PLATFORM_CONTAINS'" type="button" :disabled="graphLoading" @click="drillGraph(edge)">{{ graphTarget.categoryId?'下钻 Dataset':'查看字段' }}</button></td>
        </tr></tbody></table>
      <p v-if="!visibleGraphEdges.length" class="notice">当前过滤条件没有可展示的关系。</p>
    </div>
    <div class="catalog-actions">
      <button type="button" :disabled="graphPage<=0 || graphLoading" @click="previousGraph">上一页</button>
      <span>成员页 {{ graphPage+1 }} · 偏移 {{ graph?.offset ?? 0 }}</span>
      <button type="button" :disabled="graph?.next_offset===null || graph?.next_offset===undefined || graphLoading" @click="nextGraph">下一页成员</button>
    </div>
  </StatePanel>
</template>
