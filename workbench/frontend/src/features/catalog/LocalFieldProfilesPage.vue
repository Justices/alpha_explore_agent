<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {confirmAction} from '../../shared/ui/confirm.js'
import 'element-plus/es/components/input/style/css'
import FieldDiagnostics from '../../shared/catalog/FieldDiagnostics.vue'
import {classificationText,statusText,timeText} from '../../shared/catalog/field-diagnostics.js'
import ProfileEvidence from './ProfileEvidence.vue'
import {datasetProfile} from '../../shared/api/data-intelligence.js'
import {computed,ref,nextTick,onMounted,onUnmounted,watch} from 'vue'
import {useRoute} from 'vue-router'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {localDataProfiles,prepareFieldCatalog} from '../../shared/api/catalog.js'
import {exactScope} from '../../shared/catalog/scope.js'
import FieldFilters from '../../shared/ui/FieldFilters.vue'
import {scopeLabel} from '../../shared/ui/research-labels.js'
import {appendFieldFilters,validateFieldFilters} from '../../shared/catalog/field-filters.js'
import {fieldMetadataColumns,fieldMetadataLabel} from '../../shared/catalog/field-metadata.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import './catalog.css'
const store=useWorkbenchStore(),route=useRoute()
const scope=ref({region:'',delay:'',universe:''}),scopeReport=ref(null),datasets=ref(null),fields=ref(null)
const dataset=ref(''),datasetQuery=ref(''),fieldQuery=ref(''),datasetSize=ref(20),fieldSize=ref(25),fieldFilters=ref({})
const nativeProfile=ref(null)
const filterCount=computed(()=>appendFieldFilters(new URLSearchParams(),fieldFilters.value).size)
const filterIssue=computed(()=>validateFieldFilters(fieldFilters.value))
watch([dataset,queryScopeValue],()=>{nativeProfile.value=null})
function queryScopeValue(){return JSON.stringify(scope.value)}
const error=ref(''),message=ref(''),busy=ref(false),preparing=ref(false)
let generation=0,controller=null,disposed=false
const scopes=computed(()=>{
  const map=new Map()
  for(const row of scopeReport.value?.scopes||[]){
    const key=row.region+':'+row.delay
    if(!map.has(key))map.set(key,{region:row.region,delay:row.delay,universes:[]})
    const value=map.get(key)
    if(!value.universes.includes(row.universe))value.universes.push(row.universe)
  }
  return [...map.values()]
})
const ready=computed(()=>exactScope(scope.value,scopes.value))
const queryScope=computed(()=>({region:scope.value.region,delay:scope.value.delay,universe:scope.value.universe}))
const datasetColumns=[ {key:'id',label:'Dataset',required:true},{key:'name',label:'名称',class:'wrap'},{key:'category',label:'Category'},{key:'cached_field_count',label:'本地字段数'},{key:'fields_status',label:'字段快照'},{key:'action',label:'查看',required:true}]
const fieldColumns=[{key:'id',label:'Field ID / 描述',required:true,class:'wrap'},
  {key:'diagnostics',label:'六维诊断'},{key:'classification_tags',label:'分类与字段族',class:'wrap'},{key:'semantic_status',label:'字段含义',class:'wrap'},...fieldMetadataColumns.map(column=>({...column,hiddenByDefault:true})),{key:'profile_status',label:'画像证据'}]
const queryString=key=>typeof route.query[key]==='string'?route.query[key]:''
async function run(reader,apply){
  if(disposed)return false
  const current=++generation;controller?.abort();controller=new AbortController();busy.value=true;error.value=''
  try{const data=await reader(controller.signal);if(current!==generation)return false;apply(data);return true}
  catch(e){if(current===generation&&e.name!=='AbortError')error.value=e.message;return false}
  finally{if(current===generation)busy.value=false}
}
async function readScopes(){
  const ok=await run(signal=>localDataProfiles({signal}),data=>scopeReport.value=data)
  if(!ok)return
  if(!ready.value){
    const initial={region:queryString('region'),delay:queryString('delay'),universe:queryString('universe')}
    if(exactScope(initial,scopes.value)){
      scope.value=initial
      const id=queryString('dataset')
      if(!id){await loadDatasets(1);return}
      const found=await run(signal=>localDataProfiles({kind:'datasets',scope:initial,datasetId:id,pageSize:1,signal}),data=>{
        if(!data.items.length){message.value='当前本地范围中没有该 Dataset，请重新选择。';return}
        dataset.value=id;fieldQuery.value=queryString('field')
      })
      if(found&&dataset.value===id)await loadFields(1)
      else if(found)await loadDatasets(1)
      return
    }
    scope.value={region:'',delay:'',universe:''};datasets.value=null;fields.value=null;dataset.value=''
  }else {await loadDatasets(1);if(!disposed&&ready.value&&dataset.value)await loadFields(1)}
}
async function loadDatasets(page=1){
  if(!ready.value)return
  const selected={...queryScope.value}
  await run(signal=>localDataProfiles({kind:'datasets',scope:selected,q:datasetQuery.value,page,pageSize:datasetSize.value,pageVersion:page>1?datasets.value?.page_version:undefined,signal}),data=>datasets.value=data)
}
async function loadFields(page=1){
  if(!ready.value||!dataset.value)return
  const selected={...queryScope.value},datasetId=dataset.value
  await run(signal=>localDataProfiles({kind:'fields',scope:selected,datasetId,q:fieldQuery.value,filters:{...fieldFilters.value},page,pageSize:fieldSize.value,pageVersion:page>1?fields.value?.page_version:undefined,signal}),data=>fields.value=data)
}
const datasetSearch=ref(null), backButton=ref(null)
function selectDataset(id){
  dataset.value=id;fields.value=null;fieldQuery.value='';fieldFilters.value={}
  loadFields(1)
  nextTick(()=>backButton.value?.ref?.focus())
}
function returnToDatasets(){
  generation++;controller?.abort();busy.value=false
  dataset.value='';fields.value=null;message.value='';error.value=''
  if(!datasets.value)loadDatasets(1)
  nextTick(()=>datasetSearch.value?.focus())
}
function changeFieldFilters(value){fieldFilters.value=value;fields.value=null;generation++;controller?.abort();busy.value=false}
function clearFieldFilters(){fieldQuery.value='';changeFieldFilters({});loadFields(1)}
function changeScope(value){
  scope.value=value;dataset.value='';datasets.value=null;fields.value=null;datasetQuery.value='';fieldQuery.value='';fieldFilters.value={}
  generation++;controller?.abort();busy.value=false
  if(ready.value)loadDatasets(1)
}
async function prepare(){
  if(preparing.value||busy.value||!ready.value||!dataset.value||!store.credentials?.configured)return
  const selected={...queryScope.value},id=dataset.value
  const ok=await confirmAction({
    title:'准备平台字段目录',
    message:'仅读取平台元数据，不发起 Simulation 或模型调用。',
    details:[
      {label:'Dataset',value:id,mono:true},
      {label:'范围',value:scopeLabel(selected)}
    ],
    confirmText:'确认准备'
  })
  if(!ok||disposed||preparing.value||busy.value||!ready.value||dataset.value!==id)return
  preparing.value=true;message.value='';error.value=''
  try{
    const result=await prepareFieldCatalog(selected,id)
    if(dataset.value===id&&JSON.stringify(selected)===JSON.stringify(queryScope.value)){
      message.value=id+' 字段目录已刷新，共 '+result.count+' 个字段。'
      datasets.value=null
      await loadFields(1)
    }
  }
  catch(e){error.value=e.message}
  finally{preparing.value=false}
}
let mounted=false
onMounted(async()=>{mounted=true;if(store.credentials?.configured)await readScopes()})
watch(()=>store.credentials?.configured,enabled=>{if(!mounted)return;if(enabled)readScopes();else{generation++;controller?.abort();busy.value=false;scopeReport.value=null;scope.value={region:'',delay:'',universe:''};dataset.value='';datasets.value=null;fields.value=null}})
onUnmounted(()=>{disposed=true;generation++;controller?.abort()})
</script>
<template>
  <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error + '。已有结果可能过期。'" />
  <p v-if="message" class="notice" role="status">{{message}}</p>
  <p v-if="scopeReport?.scope_scan_limited" class="notice warn-text">范围扫描已达服务端上限，仅显示已读取范围。</p>
  <StatePanel v-if="!dataset" title="选择本地研究范围">
    <p>选择地区、延迟天数和股票池，再查看数据集的字段。仅浏览本地记录，缺失时可手动准备目录。</p>
    <p v-if="!store.credentials?.configured">请在 <RouterLink to="/system">系统管理</RouterLink> 配置账号身份。</p>
    <ScopePicker :scopes="scopes" :model-value="scope" :disabled="busy||preparing" @update:model-value="changeScope"/>
    <div class="actions"><ElButton :disabled="busy||preparing||!store.credentials?.configured" @click="readScopes">重新读取本地范围</ElButton><RouterLink to="/catalog">准备平台范围与目录</RouterLink><RouterLink to="/prestudy">独立字段预研</RouterLink></div>
    <p v-if="scopeReport&&!scopes.length">当前账号没有可读取的本地范围证据。</p>
  </StatePanel>
  <StatePanel v-if="ready&&!dataset" title="选择数据集">
    <p v-if="busy" role="status">正在读取本地数据集…</p>
    <form class="actions field-search" @submit.prevent="loadDatasets(1)"><div class="local-search"><span>搜索 Dataset</span><ElInput aria-label="搜索 Dataset" ref="datasetSearch" v-model="datasetQuery" maxlength="200" clearable/></div><ElButton native-type="submit" type="primary" :disabled="busy||preparing">查询</ElButton></form>
    <DataTable stack-on-mobile v-if="datasets?.items?.length" :columns="datasetColumns" :rows="datasets.items" row-key="id" layout-key="local-profile-datasets" label="本地 Dataset">
      <template #cell-fields_status="{row}">{{row.fields_status?statusText(row.fields_status):'未读取到快照'}}</template>
      <template #cell-action="{row}"><ElButton :disabled="busy||preparing" @click="selectDataset(row.id)">查看字段</ElButton></template>
    </DataTable>
    <p v-if="datasets&&!datasets.items.length">无匹配本地 Dataset。</p>
    <PaginationControls :result="datasets" :page-size="datasetSize" :busy="busy||preparing" @page="loadDatasets" @size="datasetSize=$event;loadDatasets(1)"/>
  </StatePanel>
  <StatePanel v-if="ready&&dataset" :title="'字段画像 · '+dataset" :empty="false">
    <template #actions><ElButton ref="backButton" :disabled="preparing" @click="returnToDatasets">返回数据集列表</ElButton></template>
    <p v-if="busy" role="status">正在读取字段资料…</p>
    <p>
      {{scopeLabel(queryScope)}} · 仅查看研究库记录
      <template v-if="fields"> · {{statusText(fields.status)}}
        <span v-if="fields.observed_at"> · {{timeText(fields.observed_at)}}</span>
        <span v-if="fields.prestudy_field_count!=null"> · 可预研 {{fields.prestudy_field_count}} 个字段</span>
      </template>
    </p>
    <form class="actions field-search" @submit.prevent="loadFields(1)">
      <div class="local-search"><span>搜索字段</span><ElInput aria-label="搜索字段" v-model="fieldQuery" type="search" maxlength="200" placeholder="字段名或描述" clearable/></div>
      <ElButton native-type="submit" type="primary" :disabled="busy||preparing||!!filterIssue">查询</ElButton>
      <ElButton :disabled="busy||preparing" @click="run(signal=>datasetProfile(queryScope,dataset,signal),value=>nativeProfile=value)">查看数据集画像</ElButton>
      <RouterLink :to="{name:'data-intelligence',query:{...queryScope,dataset}}">数据集分类</RouterLink>
    </form>
    <OnDemandDetails :label="'高级筛选' + (filterCount?'（已设置 '+filterCount+' 项）':'')">
      <FieldFilters :model-value="fieldFilters" :disabled="preparing" @update:model-value="changeFieldFilters" @clear="clearFieldFilters"/>
    </OnDemandDetails>
    <p v-if="!fields&&!busy&&!error" :class="{'warn-text':filterIssue}">{{filterIssue||'筛选条件已改变，请点击查询。'}}</p>
    <template v-if="nativeProfile">
      <p v-if="nativeProfile.status==='NOT_PREPARED'">本地 Dataset 目录未准备。</p>
      <template v-else>
        <p>{{nativeProfile.dataset.description||nativeProfile.dataset.name}} · 独立语义 {{nativeProfile.individual_dataset_semantics.status}}</p>
        <p v-for="c in nativeProfile.individual_dataset_semantics.claims" :key="c.axis">{{c.axis}} · {{c.statement}}（{{c.limitations}}）</p>
        <p v-for="(source,kind) in nativeProfile.classifications" :key="kind">{{kind}} · {{source.status}} · {{source.tags.map(t=>t.axis+' / '+t.label).join('、')}}</p>
        <p v-if="nativeProfile.disagreeing_axes.length" class="warn-text">来源间标签不同 {{nativeProfile.disagreeing_axes.join('、')}}</p>
        <ProfileEvidence :scope="queryScope" :target="{kind:'dataset_semantics',dataset_id:dataset,entity_id:dataset}"/>
      </template>
    </template>
    <p v-if="fields?.filter_metadata_missing&&Object.keys(fields.filter_metadata_missing).length" class="notice warn-text" role="status">当前目录缺少已启用条件的原始元数据：<span v-for="(count,key) in fields.filter_metadata_missing" :key="key">{{key}} {{count}} 条；</span>这些字段已排除，结果不等于平台实时筛选结果。</p>
    <DataTable stack-on-mobile v-if="fields?.items?.length" :columns="fieldColumns" :rows="fields.items" row-key="id" layout-key="local-field-profiles" label="字段画像">
      <template #cell-id="{row}"><div class="fd-field-id"><strong>{{row.id}}</strong><div class="muted">{{row.description||'无描述'}}</div></div></template>
      <template #cell-classification_tags="{row}">
        {{classificationText(row.classification_status,fields.taxonomy_status)}}
        <div v-for="tag in row.classification_tags" :key="tag.axis+tag.label">{{tag.axis}} · {{tag.label}}</div>
        <div v-for="f in row.family_refs" :key="f.family_id">{{f.label}} · {{f.version.slice(0,12)}}</div>
        <span class="warn-text" v-if="row.conflicting_axes?.length">冲突 {{row.conflicting_axes.join('、')}}</span>
      </template>
      <template #cell-semantic_status="{row}">
        {{statusText(row.semantic_status)}}
        <p v-if="row.semantic_reason">{{row.semantic_reason}}</p>
        <p v-for="c in row.semantic_claims" :key="c.axis">{{c.axis}} · {{c.statement}}（{{c.limitations}}）</p>
        <ProfileEvidence :scope="queryScope" :target="{kind:'field_semantics',dataset_id:dataset,entity_id:row.id}"/>
      </template>
      <template v-for="column in fieldMetadataColumns" :key="column.key" #[`cell-${column.key}`]="{row}">{{fieldMetadataLabel(row,column.key)}}</template>
      <template #cell-profile_status="{row}">{{statusText(row.profile_status)}}<div v-if="row.profile_observed_at">{{timeText(row.profile_observed_at)}}</div></template>
      <template #cell-diagnostics="{row}"><FieldDiagnostics :row="row" :scope="queryScope"/></template>
    </DataTable>
    <p v-if="fields&&!fields.items.length">{{fields.status==='EMPTY'?'尚未读取到本地字段目录，可手动准备。':'没有匹配的字段，请调整搜索或筛选条件。'}}</p>
    <PaginationControls :result="fields" :page-size="fieldSize" :busy="busy||preparing" @page="loadFields" @size="fieldSize=$event;loadFields(1)"/>
    <div class="actions">
      <ElButton :disabled="busy||preparing||!store.credentials?.configured" @click="prepare">{{preparing?'正在准备…':'准备平台字段目录'}}</ElButton>
      <span class="muted">仅手动准备时读取平台元数据。</span>
    </div>
  </StatePanel>
</template>
<style scoped>
.field-search{align-items:flex-end}
.local-search{display:grid;gap:5px;width:min(290px,100%);min-width:0;color:var(--muted);font-size:13px}
</style>
