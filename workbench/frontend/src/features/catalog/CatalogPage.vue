<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElOption, ElTabPane, ElTabs } from 'element-plus'
import 'element-plus/es/components/tabs/style/css'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { catalogSettings, catalogDatasetPage, prepareFieldCatalog } from '../../shared/api/catalog.js'
import { exactScope } from '../../shared/catalog/scope.js'
import DataTable from '../../shared/ui/DataTable.vue'
import FilterBar from '../../shared/ui/FilterBar.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import { confirmAction } from '../../shared/ui/confirm.js'
import SelectField from '../../shared/ui/SelectField.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import CatalogFields from './CatalogFields.vue'
import CategoryOverview from './CategoryOverview.vue'
import ClassificationGraph from './ClassificationGraph.vue'
import DatasetProfile from './DatasetProfile.vue'
import './catalog.css'

const props=defineProps({area:{type:String,default:'platform'}})
const isCognition=computed(()=>props.area==='cognition')
const route=useRoute(),router=useRouter()
const queryText=key=>typeof route.query[key]==='string'?route.query[key]:''
const initialScope={region:queryText('region'),delay:queryText('delay'),universe:queryText('universe')}
let initialDataset=isCognition.value?queryText('dataset'):''
const store=useWorkbenchStore()
const scope=ref({region:'',delay:'',universe:''})
const settings=ref(null),catalog=ref(null)
const category=ref(''),dataset=ref('')
const tab=ref(initialDataset?'dataset':'categories')
const browser=ref(null),profilePane=ref(null),fieldPane=ref(null),graphPane=ref(null)
const settingsError=ref(''),catalogError=ref(''),navigationError=ref('')
const settingsLoading=ref(false),catalogLoading=ref(false)
const preparingDataset=ref(''),prepareNotice=ref(''),prepareError=ref('')
const graphRevision=ref(0),directoryRevision=ref(0)
let settingsController=null,catalogController=null
let settingsGen=0,catalogGen=0
const ready=computed(()=>exactScope(scope.value,settings.value?.scopes))
const scopeParams=computed(()=>({region:scope.value.region,delay:scope.value.delay,universe:scope.value.universe}))
const rawCategories=computed(()=>catalog.value?.categories || [])
const datasetRows=computed(()=>catalog.value?.complete?catalog.value.items:[])
const datasets=computed(()=>catalog.value?.complete&&isCognition.value
  ? catalog.value.dataset_ids.map(id=>({id})) : datasetRows.value)
const available=computed(()=>ready.value && store.credentials?.configured && catalog.value?.complete===true)
const graphCategories=computed(()=>rawCategories.value.filter(row=>!category.value||row.id===category.value))
const guidance=computed(()=>{
  if(!store.credentials?.configured)return '请先在系统管理中配置 BRAIN 凭证。'
  if(settingsLoading.value)return '正在读取平台设置…'
  if(settingsError.value)return '请刷新平台设置后重新选择研究范围。'
  if(!ready.value)return '请先在上方选择地区、延迟和股票池。'
  if(catalogLoading.value)return '正在读取 Dataset 目录…'
  if(!available.value)return '目录尚未完整读取，请刷新 Dataset 目录后再查询。'
  return ''
})
const datasetOptionCache=new Map()
let optionVersion=null
const datasetOptions=computed(()=>{
  const rows=[...datasetRows.value]
  if(dataset.value&&!rows.some(row=>row.id===dataset.value)){
    const selected=datasetOptionCache.get(dataset.value)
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
        else {
          if(initialDataset)navigationError.value='链接中的范围不可用，请重新选择研究范围。'
          initialDataset=''
          scope.value={region:'',delay:'',universe:''}
        }
      }
    }
  } catch(e){
    if(generation===settingsGen && e.name!=='AbortError'){settings.value=null;settingsError.value=e.message}
  } finally{if(generation===settingsGen)settingsLoading.value=false}
}
async function loadDatasets(refresh=false,page=datasetPage.value){
  if(ready.value)navigationError.value=''
  if(refresh)directoryRevision.value++
  datasetPage.value=page
  const generation=++catalogGen
  catalogController?.abort();catalogController=new AbortController()
  catalog.value=null;catalogError.value='';catalogLoading.value=false
  if(!ready.value) return
  catalogLoading.value=true
  try {
    const data=await catalogDatasetPage(scopeParams.value,{category:category.value,refresh,signal:catalogController.signal,page,pageSize:datasetSize.value,q:datasetFilter.value,direction:datasetDirection.value,includeIds:isCognition.value})
    if(generation===catalogGen) {
      catalog.value=data;datasetPage.value=data.page
      if(optionVersion!==data.catalog_version||!data.complete){
        datasetOptionCache.clear()
        if(optionVersion&&dataset.value){
          dataset.value=''
          directoryRevision.value++
        }
      }
      optionVersion=data.catalog_version
      if(!isCognition.value){
        for(const row of data.items||[])datasetOptionCache.set(row.id,row)
      }
      if(initialDataset && data.complete===true){
        const target=initialDataset;initialDataset=''
        chooseDataset(target,false)
      }
    }
  } catch(e){if(generation===catalogGen && e.name!=='AbortError')catalogError.value=e.message}
  finally{if(generation===catalogGen)catalogLoading.value=false}
}
watch([scope,category],()=>{
  datasetOptionCache.clear()
  directoryRevision.value++
  dataset.value=''
  if(!ready.value)category.value=''
  datasetQuery.value='';datasetFilter.value='';datasetPage.value=1
  loadDatasets(false,1)
})
watch(()=>store.credentials?.configured,enabled=>{
  if(enabled)loadSettings()
  else{
    settingsGen++;catalogGen++
    settingsController?.abort();catalogController?.abort()
    settings.value=null;catalog.value=null
    settingsLoading.value=false;catalogLoading.value=false
  }
})
function switchScope(value){
  initialDataset='';scope.value=value;category.value='';dataset.value=''
  navigationError.value='';prepareNotice.value='';prepareError.value=''
}
async function prepareDatasetFields(datasetId){
  if(!ready.value||!datasetId||preparingDataset.value)return
  const ok=await confirmAction({
    title:'准备字段目录',
    message:'仅读取平台元数据，不调用模型、不发起 Simulation。',
    details:[
      {label:'Dataset',value:datasetId,mono:true},
      {label:'范围',value:[scopeParams.value.region,'D'+scopeParams.value.delay,scopeParams.value.universe].filter(Boolean).join(' / ')}
    ],
    confirmText:'确认准备'
  })
  if(!ok||!ready.value||preparingDataset.value)return
  preparingDataset.value=datasetId;prepareNotice.value='';prepareError.value=''
  try{
    const result=await prepareFieldCatalog(scopeParams.value,datasetId)
    prepareNotice.value=datasetId+' 字段目录已刷新，共 '+result.count+' 个字段。请重新读取字段分区以查看结果。'
  }catch(e){prepareError.value=e.message}
  finally{preparingDataset.value=''}
}

// The tab bar sticks while the result list scrolls. Reveal the new pane's controls
// even when both the previous and the next pane have long lists.
watch(tab,()=>{
  navigationError.value=''
  if(browser.value?.getBoundingClientRect().top<0)browser.value.scrollIntoView({block:'start'})
})

// Only explicit cross-pane actions load a target.
async function showTab(name,focus=true){
  tab.value=name
  await nextTick()
  if(!available.value||tab.value!==name)return false
  if(focus){
    const active=browser.value?.querySelector('[role="tab"][aria-selected="true"]')
    active?.focus({preventScroll:true})
    active?.scrollIntoView({block:'nearest'})
  }
  return true
}
function hasDataset(id){
  if(!available.value)return false
  if(datasets.value.some(row=>row.id===id))return true
  navigationError.value='跳转 Dataset 不在当前有效目录内，请重新选择。'
  return false
}
async function chooseDataset(id,focus=true){
  if(!hasDataset(id))return
  if(!isCognition.value){
    return router.push({name:'data-intelligence',query:{...scopeParams.value,dataset:id}})
  }
  dataset.value=id
  if(await showTab('dataset',focus))profilePane.value?.load()
}
async function openGraph(target){
  if(await showTab('graph'))graphPane.value?.open(target)
}
async function openField(id,field){
  if(!hasDataset(id))return
  dataset.value=id
  if(await showTab('fields'))fieldPane.value?.locateField(field)
}

onMounted(()=>{if(store.credentials?.configured)loadSettings()})
onUnmounted(()=>{
  settingsGen++;catalogGen++
  settingsController?.abort();catalogController?.abort()
})
const datasetColumns=[{"key":"c0","label":"Dataset","required":true,"class":"mono"},{"key":"c1","label":"类别"},{"key":"c2","label":"所属 Universe"},{"key":"c3","label":"字段数（平台报告）"},{"key":"c4","label":"操作","required":true}]
</script>
<template>
  <StatePanel v-if="isCognition" title="研究范围" class="profile-scope">
    <template #actions>
      <div class="actions">
        <ElButton :disabled="!store.credentials?.configured || settingsLoading" @click="loadSettings(true)">刷新平台设置</ElButton>
        <ElButton v-if="ready" :disabled="catalogLoading || settingsLoading" @click="loadDatasets(true)">刷新 Dataset 目录</ElButton>
      </div>
    </template>
    <div class="profile-scope-fields">
      <ScopePicker :model-value="scope" :scopes="settings?.scopes || []"
        :disabled="!store.credentials?.configured || settingsLoading" @update:model-value="switchScope" />
      <SelectField label="Category（可选）" v-model="category" :disabled="!ready || catalogLoading || settingsLoading"
        empty-label="全部原生 Category" filterable>
        <ElOption v-for="row in rawCategories" :key="row.id" :value="row.id" :label="row.name || row.id" />
      </SelectField>
    </div>
    <ElAlert v-if="settingsError" type="error" :closable="false" show-icon :title="'平台范围读取失败：'+settingsError"/>
    <ElAlert v-if="catalogError" type="error" :closable="false" show-icon :title="catalogError"/>
    <p v-if="catalog && !catalog.complete" class="notice warn-text" role="status">{{ sourceNote }}</p>
    <div class="profile-sources">
      <span v-if="available" role="status">{{ catalog.catalog_count ? '目录完整 · '+catalog.catalog_count+' 个数据集' : '目录完整，暂无匹配数据集' }}</span>
      <span v-else>可浏览 D0 目录，Regular 研究固定使用 D1。</span>
      <OnDemandDetails v-if="settings" label="来源与观测时间">
        <p>平台设置 {{ settings.cache_status || '未知' }} · 观测 {{ settings.observed_at || '未知' }}</p>
        <p v-if="catalog">{{ sourceNote }}</p>
      </OnDemandDetails>
    </div>
  </StatePanel>
  <template v-else>
    <StatePanel title="选择研究范围">
      <p>按地区、延迟天数和股票池查找平台数据。可浏览 D0 目录，Regular 研究固定使用 D1。</p>
      <p v-if="!store.credentials?.configured" class="notice warn-text">请先在“系统管理”中配置 BRAIN 凭证；目录不可用时不会显示伪造示例。</p>
      <ElAlert v-if="settingsError" type="error" :closable="false" show-icon :title="'平台范围读取失败：' + settingsError" />
      <p v-if="settingsLoading" class="notice">正在读取平台设置…</p>
      <div class="form-row">
        <ElButton :disabled="settingsLoading || !store.credentials?.configured" @click="loadSettings(true)">刷新平台设置</ElButton>
        <span v-if="settings && !settingsLoading" class="muted">来源 {{ settings?.cache_status || '未知' }} · 观测 {{ settings?.observed_at || '未知' }}</span>
      </div>
      <ScopePicker :model-value="scope" :scopes="settings?.scopes || []" :disabled="!store.credentials?.configured || settingsLoading" @update:model-value="switchScope" />
    </StatePanel>

    <StatePanel v-if="ready" title="Dataset / Category 目录">
      <div class="form-row">
        <SelectField label="Category（可选）" v-model="category" :disabled="catalogLoading" empty-label="全部原生 Category" filterable>
          <ElOption v-for="row in rawCategories" :key="row.id" :value="row.id" :label="row.name || row.id" />
        </SelectField>
        <ElButton :disabled="catalogLoading" @click="loadDatasets(true)">刷新 Dataset 目录</ElButton>
      </div>
      <ElAlert v-if="catalogError" type="error" :closable="false" show-icon :title="catalogError" />
      <p v-if="catalogLoading" class="notice">正在读取 Dataset 目录…</p>
      <p class="notice">{{ sourceNote }}</p>
      <p v-if="prepareNotice" class="notice" role="status">{{ prepareNotice }}</p>
      <ElAlert v-if="prepareError" type="error" :closable="false" show-icon :title="prepareError" />
      <FilterBar v-model:query="datasetQuery" :direction="datasetDirection" :busy="catalogLoading" placeholder="Dataset ID / 名称 / Category" sort-label="Dataset ID" @search="searchDatasets" @order="orderDatasets" @refresh="loadDatasets(false)" />
      <DataTable stack-on-mobile v-if="catalog?.complete && datasetRows.length" :columns="datasetColumns" :rows="datasetRows" row-key="id" layout-key="datasets" label="Dataset 目录">
        <template #cell-c0="{row}">{{ row.id }} · {{ row.name || '未知' }}</template>
        <template #cell-c1="{row}">{{ row.categories?.join('、') || '未知' }}</template>
        <template #cell-c2="{row}">{{ row.universes?.join('、') || '未知' }}</template>
        <template #cell-c3="{row}">{{ row.field_count ?? '未报告' }}</template>
        <template #cell-c4="{row}"><div class="actions"><ElButton @click="chooseDataset(row.id)">查看画像</ElButton><ElButton :disabled="preparingDataset!==''" @click="prepareDatasetFields(row.id)">{{ preparingDataset===row.id?'准备中…':'准备字段目录' }}</ElButton></div></template>
      </DataTable>
      <p v-else-if="catalog?.complete && !catalog.catalog_count" class="notice">平台返回了完整但无匹配的数据集目录。</p>
      <p v-else-if="catalog?.complete && !datasetRows.length" class="notice">当前搜索无匹配 Dataset。</p>
      <PaginationControls v-if="catalog?.complete" :result="catalog" :page-size="datasetSize" :busy="catalogLoading" @page="goDatasetPage" @size="resizeDatasets" />
    </StatePanel>

    <StatePanel v-if="ready" title="平台字段浏览">
      <CatalogFields :key="directoryRevision" v-model:dataset="dataset" :scope="scopeParams" :category="category"
        :datasets="datasetOptions" :disabled="!available" :native-filter="settings?.native_field_filter===true"/>
    </StatePanel>
  </template>

  <section v-if="isCognition" ref="browser" class="panel profile-browser" aria-label="画像与分类查询">
    <ElAlert v-if="navigationError" type="warning" show-icon :title="navigationError" @close="navigationError=''"/>
    <ElTabs v-model="tab">
      <ElTabPane name="categories" label="分类概览" lazy>
        <CategoryOverview v-if="available" :scope="scopeParams" :category="category"
          @select="chooseDataset" @graph="openGraph" @published="graphRevision++"/>
      </ElTabPane>
      <ElTabPane name="dataset" label="数据集画像" lazy>
        <DatasetProfile v-if="available" ref="profilePane" v-model:dataset="dataset" :scope="scopeParams"
          :datasets="datasets" @graph="openGraph" @published="graphRevision++"/>
      </ElTabPane>
      <ElTabPane name="fields" label="字段目录" lazy>
        <CatalogFields v-if="available" ref="fieldPane" v-model:dataset="dataset" :scope="scopeParams"
          :category="category" :datasets="datasets" :native-filter="settings?.native_field_filter===true" profile/>
      </ElTabPane>
      <ElTabPane name="graph" label="关系图谱" lazy>
        <ClassificationGraph v-if="available" ref="graphPane" :key="graphRevision" :scope="scopeParams"
          :categories="graphCategories" :datasets="datasets" @dataset="chooseDataset" @field="openField"/>
      </ElTabPane>
    </ElTabs>
    <p v-if="guidance" class="notice" role="status">{{ guidance }}</p>
  </section>
</template>
