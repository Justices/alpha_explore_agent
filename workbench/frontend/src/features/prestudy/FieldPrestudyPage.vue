<script setup>
import { ElAlert, ElButton, ElCheckbox, ElInput, ElOption, ElTag } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { confirmAction } from '../../shared/ui/confirm.js'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { catalogSettings, catalogDatasetPage, catalogFields } from '../../shared/api/catalog.js'
import { issueFieldPrestudy, readPrestudyReceipt } from '../../shared/api/prestudy.js'
import { rejectedSubmission } from '../../shared/api/http.js'
import { exactScope } from '../../shared/catalog/scope.js'
import FieldFilters from '../../shared/ui/FieldFilters.vue'
import {validateFieldFilters} from '../../shared/catalog/field-filters.js'
import {fieldMetadataColumns,fieldMetadataLabel} from '../../shared/catalog/field-metadata.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import CapacitySummary from '../../shared/ui/CapacitySummary.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import StickyActionBar from '../../shared/ui/StickyActionBar.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
import { makePrestudyRequest, prestudySelectionCount, previewProbeBudget } from './prestudy.js'
import DiagnosticPending from './DiagnosticPending.vue'
import {reasonText,statusText} from '../../shared/catalog/field-diagnostics.js'
import './prestudy.css'

const store=useWorkbenchStore()
const scope=ref({region:'',delay:'',universe:''}),settings=ref(null),directory=ref(null),dataset=ref('')
const directoryPageSize=ref(20),directorySearch=ref(''),category=ref(''),categories=ref([]),datasetOptionCache=new Map()
let directorySearchTimer=null,fieldSearchTimer=null,bulkAbort=null,bulkGeneration=0
const bulkBusy=ref(false),bulkError=ref('')
const selection=ref({}),budgetCap=ref(''),simulationSlots=ref(2)
const fields=ref(null),cursors=ref([null]),page=ref(0),q=ref(''),fieldFilters=ref({})
const settingsLoading=ref(false),directoryLoading=ref(false),loadingFields=ref(false),busy=ref(false)
const error=ref(''),fieldError=ref(''),message=ref(''),lastReceipt=ref(null),blocked=ref(false)
let settingsGeneration=0,directoryGeneration=0,fieldGeneration=0,settingsAbort=null,directoryAbort=null,fieldAbort=null
const pendingSlot=store.pendingSlot('prestudy.operation')
const operation={fingerprint:'',id:pendingSlot.get()||''}
blocked.value=!!operation.id
const remaining=computed(()=>(lastReceipt.value?.tasks||[]).filter(t=>!t.accepted&&!t.deleted&&t.can_continue===true))
const validScope=computed(()=>exactScope(scope.value,settings.value?.scopes)&&String(scope.value.delay)==='1')
const datasets=computed(()=>directory.value?.complete?directory.value.items:[])
const datasetOptions=computed(()=>{const rows=[...datasets.value];const selected=datasetOptionCache.get(dataset.value);if(selected&&!rows.some(row=>row.id===selected.id))rows.unshift(selected);return rows})
const selectedCount=computed(()=>prestudySelectionCount(selection.value))
const firstPassEstimate=computed(()=>selectedCount.value*6)
const fullTemplateEstimate=computed(()=>selectedCount.value*12)
const groups=computed(()=>Object.entries(selection.value).filter(([,items])=>Object.keys(items||{}).length).sort(([a],[b])=>a.localeCompare(b)))
const selectedForCurrent=computed(()=>selection.value[dataset.value]||{})
const rows=computed(()=>fields.value?.items||[])
const eligibleField=item=>item.prestudy_eligible&&['MATRIX','VECTOR'].includes(item.type)&&/^[0-9a-f]{64}$/.test(item.definition_sha256||'')
const eligibleRows=computed(()=>rows.value.filter(eligibleField))
const eligibleKeys=computed(()=>eligibleRows.value.map(item=>item.id))
const currentKeys=computed(()=>Object.keys(selectedForCurrent.value))
const payloadPreview=computed(()=>{
  try{return makePrestudyRequest(scope.value,selection.value,budgetCap.value,simulationSlots.value)}
  catch(e){return {error:e.message}}
})
const budgetPreview=computed(()=>payloadPreview.value.error?null:
  previewProbeBudget(payloadPreview.value.groups,payloadPreview.value.simulation_budget_cap))
function cancelBulk(){bulkGeneration++;bulkAbort?.abort();bulkBusy.value=false;bulkError.value=''}
function clearFields(){
  cancelBulk()
  clearTimeout(fieldSearchTimer);fieldSearchTimer=null
  fieldGeneration++;fieldAbort?.abort();fields.value=null;fieldError.value='';loadingFields.value=false
  cursors.value=[null];page.value=0
}
async function loadScope(){
  if(!store.credentials?.configured)return
  const gen=++settingsGeneration;settingsAbort?.abort();settingsAbort=new AbortController()
  settingsLoading.value=true;error.value=''
  try{
    const response=await catalogSettings({signal:settingsAbort.signal})
    if(gen===settingsGeneration)settings.value=response
  }catch(e){if(gen===settingsGeneration&&e.name!=='AbortError')error.value=e.message}
  finally{if(gen===settingsGeneration)settingsLoading.value=false}
}
async function loadDirectory({page=1,reset=false}={}){
  const gen=++directoryGeneration;directoryAbort?.abort();directoryAbort=new AbortController()
  clearTimeout(directorySearchTimer);directorySearchTimer=null
  if(reset){directory.value=null;category.value='';categories.value=[];directorySearch.value='';dataset.value='';q.value='';fieldFilters.value={};clearSelection();datasetOptionCache.clear();clearFields()}
  if(!validScope.value||!store.credentials?.configured){directoryLoading.value=false;return}
  directoryLoading.value=true;error.value=''
  try{
    const response=await catalogDatasetPage(scope.value,{signal:directoryAbort.signal,page,pageSize:directoryPageSize.value,q:directorySearch.value,category:category.value})
    if(gen===directoryGeneration){
      if(!response.complete||directory.value?.catalog_version!==response.catalog_version){
        if(dataset.value)error.value='目录已变化，请重新选择 Dataset 和字段。'
        dataset.value='';datasetOptionCache.clear();q.value='';fieldFilters.value={};clearSelection();clearFields()
      }
      directory.value=response
      categories.value=response.categories
      if(response.complete)for(const row of response.items)datasetOptionCache.set(row.id,row)
    }
  }catch(e){if(gen===directoryGeneration&&e.name!=='AbortError'){directory.value=null;dataset.value='';q.value='';datasetOptionCache.clear();clearSelection();clearFields();error.value=e.message}}
  finally{if(gen===directoryGeneration)directoryLoading.value=false}
}
function changeDirectoryPage(page){
  if(directoryLoading.value||!Number.isInteger(page)||page<1||page>(directory.value?.total_pages||1))return
  loadDirectory({page})
}
function changeDirectoryPageSize(size){
  if(directoryLoading.value)return
  directoryPageSize.value=size;changeDirectoryPage(1)
}
watch(scope,()=>loadDirectory({page:1,reset:true}))
function changeDirectorySearch(value){
  directorySearch.value=value
  clearTimeout(directorySearchTimer)
  directorySearchTimer=setTimeout(()=>loadDirectory({page:1}),250)
}
function changeCategory(value){
  if(value===category.value)return
  category.value=value
  directory.value=null
  directorySearch.value=''
  dataset.value='';q.value='';fieldFilters.value={};clearSelection();clearFields()
  datasetOptionCache.clear()
  loadDirectory({page:1})
}
function selectDataset(value){
  if(directoryLoading.value||directory.value?.complete!==true||value===dataset.value)return
  if(value&&!datasetOptionCache.has(value))return
  dataset.value=value;q.value='';fieldFilters.value={};clearSelection();clearFields()
  if(value)queryFields()
}
function scheduleFieldQuery(){
  clearFields()
  const validation=validateFieldFilters(fieldFilters.value)
  if(validation){fieldError.value=validation;return}
  if(dataset.value&&!fieldFilters.value.platform_filter)fieldSearchTimer=setTimeout(()=>{fieldSearchTimer=null;queryFields()},250)
}
function changeFieldSearch(value){q.value=value;scheduleFieldQuery()}
function changeFieldFilters(value){fieldFilters.value=value;scheduleFieldQuery()}
function clearFieldFilters(){q.value='';fieldFilters.value={};scheduleFieldQuery()}
watch(()=>store.credentials?.configured,v=>{
  if(v)loadScope()
  else {settingsGeneration++;directoryGeneration++;fieldGeneration++;settingsAbort?.abort();directoryAbort?.abort();fieldAbort?.abort();settings.value=null;directory.value=null;category.value='';categories.value=[];directorySearch.value='';dataset.value='';q.value='';datasetOptionCache.clear();clearTimeout(directorySearchTimer);clearSelection();clearFields();settingsLoading.value=false;directoryLoading.value=false}
})
async function queryFields({cursor=null,number=0,refresh=false}={}){
  if(busy.value||bulkBusy.value||loadingFields.value||!store.credentials?.configured||!validScope.value||!dataset.value||directory.value?.complete!==true)return
  clearTimeout(fieldSearchTimer);fieldSearchTimer=null
  const requestedDataset=dataset.value,requestedScope={...scope.value},requestedQuery=q.value.trim()
  const gen=++fieldGeneration;fieldAbort?.abort();fieldAbort=new AbortController()
  loadingFields.value=true;fieldError.value=''
  try{
    const result=await catalogFields(requestedScope,{
      datasetId:requestedDataset,category:category.value,q:requestedQuery,filters:{...fieldFilters.value},cursor,pageSize:25,refresh,signal:fieldAbort.signal
    })
    if(gen!==fieldGeneration||dataset.value!==requestedDataset)return
    if(result.partition_dataset_id!==requestedDataset)throw new Error('字段目录分区与所选 Dataset 不一致')
    if(selectedCount.value&&selectionVersion!==result.snapshot_sha256){
      clearSelection()
      fieldError.value='字段目录已变化，请重新核对字段定义后再选择。'
    }
    fields.value=result;page.value=number
    cursors.value=[...cursors.value.slice(0,number),cursor]
    if(result.next_cursor)cursors.value[number+1]=result.next_cursor
  }catch(e){if(gen===fieldGeneration&&e.name!=='AbortError'){fields.value=null;fieldError.value=e.message}}
  finally{if(gen===fieldGeneration)loadingFields.value=false}
}
let selectionVersion=null
function applyFields(items){
  const existing=selectedForCurrent.value
  const valid=items.filter(eligibleField)
  const keys=mergeSelection(Object.keys(existing),valid.map(item=>item.id),100)
  if(!keys){bulkError.value='最多选择 100 个字段；请缩小搜索范围或取消部分选择。';return false}
  const update={...existing}
  for(const item of valid)update[item.id]=item.definition_sha256
  selectionVersion=fields.value.snapshot_sha256
  selection.value=Object.keys(update).length?{[dataset.value]:update}:{}
  bulkError.value=''
  return true
}
function deselectPage(){
  const keys=removeSelectionKeys(currentKeys.value,eligibleKeys.value)
  selection.value=keys.length?{[dataset.value]:Object.fromEntries(keys.map(id=>[id,selectedForCurrent.value[id]]))}:{}
  bulkError.value=''
}
function toggleField(item) {
  if(busy.value||bulkBusy.value||loadingFields.value||fields.value?.partition_dataset_id!==dataset.value||!eligibleField(item))return
  if(selectedForCurrent.value[item.id]===item.definition_sha256){
    const keys=removeSelectionKeys(currentKeys.value,[item.id])
    selection.value=keys.length?{[dataset.value]:Object.fromEntries(keys.map(id=>[id,selectedForCurrent.value[id]]))}:{}
    bulkError.value=''
  }else applyFields([item])
}
function clearSelection(){selection.value={};selectionVersion=null;budgetCap.value='';bulkError.value=''}
async function selectAllFields(){
  if(bulkBusy.value||busy.value||loadingFields.value||!dataset.value||!validScope.value||!fields.value)return
  const gen=++bulkGeneration
  bulkAbort?.abort();bulkAbort=new AbortController()
  const requestedDataset=dataset.value,requestedScope={...scope.value},requestedQuery=q.value.trim(),requestedCategory=category.value,requestedFilters={...fieldFilters.value}
  bulkBusy.value=true;bulkError.value=''
  try{
    const items=new Map(),seen=new Set()
    let cursor=null
    // Each cursor is bound by the server to the exact field partition/snapshot.
    do{
      const result=await catalogFields(requestedScope,{datasetId:requestedDataset,category:requestedCategory,q:requestedQuery,filters:requestedFilters,cursor,pageSize:100,signal:bulkAbort.signal})
      if(gen!==bulkGeneration)return
      if(result.partition_dataset_id!==requestedDataset)throw new Error('字段目录分区与所选 Dataset 不一致')
      if(!result.snapshot_sha256||result.snapshot_sha256!==fields.value?.snapshot_sha256||result.query_snapshot_sha256!==fields.value?.query_snapshot_sha256)throw new Error('字段目录或筛选结果快照已变化，请重新读取后再全选')
      for(const item of result.items){
        if(!eligibleField(item))continue
        if(items.has(item.id)&&items.get(item.id).definition_sha256!==item.definition_sha256)throw new Error('字段定义在分页期间发生变化')
        items.set(item.id,item)
      }
      if(mergeSelection(currentKeys.value,[...items.keys()],100)===null)throw new Error('搜索结果与已有选择超过 100 个字段，未修改选择；请缩小搜索范围或全选当前页。')
      cursor=result.next_cursor
      if(cursor&&seen.has(cursor))throw new Error('字段目录分页游标重复')
      if(cursor)seen.add(cursor)
      if(!cursor&&!result.complete)throw new Error('字段目录扫描不完整，未执行全选')
    }while(cursor)
    if(gen===bulkGeneration)applyFields([...items.values()])
  }catch(e){if(gen===bulkGeneration&&e.name!=='AbortError')bulkError.value=e.message}
  finally{if(gen===bulkGeneration)bulkBusy.value=false}
}
function operationRequest(body){
  const fingerprint=JSON.stringify(body)
  if(operation.fingerprint!==fingerprint){operation.fingerprint=fingerprint;operation.id=crypto.randomUUID().replaceAll('-','')}
  return {...body,operation_id:operation.id}
}
async function submit(){
  if(busy.value||bulkBusy.value||blocked.value||directoryLoading.value||!store.credentials?.configured||!validScope.value||directory.value?.complete!==true)return
  let request
  try{request=makePrestudyRequest(scope.value,selection.value,budgetCap.value,simulationSlots.value)}
  catch(e){error.value=e.message;return}
  const budget=previewProbeBudget(request.groups,request.simulation_budget_cap)
  const ok=await confirmAction({
    title:'授权真实字段诊断',
    message:'明确授权：为 '+selectedCount.value+' 个字段按探针计划执行 BRAIN 真实诊断 Simulation？目录证据和缓存可减少实际提交量。本操作不调用研究模型、不自动生成候选、不提交 Alpha。',
    details:[
      {label:'已选规模',value:selectedCount.value+' 个字段 / '+request.groups.length+' 个 Dataset'},
      {label:'诊断上限',value:'最多 '+budget.total+' 条候选表达式'},
      {label:'回测槽位',value:'每个 Dataset 申请 '+request.simulation_slots+' 个共享回测槽位'}
    ],
    warning:'确认已核对冻结字段摘要与账号槽位。',
    tone:'warning',
    confirmText:'授权并启动诊断'
  })
  if(!ok||busy.value||bulkBusy.value||blocked.value||directoryLoading.value||!store.credentials?.configured||!validScope.value||directory.value?.complete!==true)return
  busy.value=true;error.value='';message.value=''
  let sent=false
  try{
    const payload=operationRequest(request)
    pendingSlot.save(payload.operation_id)
    sent=true
    const result=await issueFieldPrestudy(payload)
    lastReceipt.value=result
    message.value=result.status==='PARTIAL' ? '部分分组尚未受理，请核对任务回执。'
      : '已受理 '+result.tasks.length+' 个 Dataset 分组。请在任务列表查看排队和回测进度。'
    blocked.value=true
    await store.refresh()
  }catch(e){
    if(!sent||rejectedSubmission(e)){
      if(sent)pendingSlot.clear()
      operation.id='';operation.fingerprint=''
      blocked.value=false
      error.value=e.message+(sent?'。本次请求已被拒绝，请修正后重新确认。':'。未发送请求，请检查浏览器待办存储。')
    }else{
      error.value=e.message+'。请核对原操作号 '+operation.id+'，不要重复提交。'
      blocked.value=true
    }
  }finally{busy.value=false}
}
async function inspectBeforeRetry(){
  if(busy.value||!operation.id)return
  busy.value=true
  try{
    lastReceipt.value=await readPrestudyReceipt(operation.id)
    error.value=''
    message.value=lastReceipt.value.status==='PARTIAL'?'部分目标尚未登记，已登记目标保持原预算。':'原计划已受理。'
    if(lastReceipt.value.status==='ADMITTED')pendingSlot.clear()
  }catch(e){error.value=e.message+'。原操作号 '+operation.id}
  finally{busy.value=false}
}
async function continueAdmission(){
  const targets=remaining.value.map(t=>t.operation_id)
  if(busy.value||!targets.length)return
  const ok=await confirmAction({
    title:'继续受理未登记目标',
    message:'确认沿用原预算和字段定义，仅继续受理未登记的 '+targets.length+' 个目标？',
    details:[{label:'原操作号',value:operation.id,mono:true},{label:'待受理目标数',value:targets.length}],
    tone:'warning',
    confirmText:'确认继续受理'
  })
  if(!ok||busy.value||!remaining.value.length)return
  busy.value=true
  try{
    lastReceipt.value=await issueFieldPrestudy({mode:'continue_admission',operation_id:operation.id,
      plan_sha256:lastReceipt.value.plan_sha256,target_operation_ids:targets,allow_brain_simulation:true})
    message.value=lastReceipt.value.status==='ADMITTED'?'全部目标已受理。':'仍有未登记目标，请核对回执。'
    if(lastReceipt.value.status==='ADMITTED')pendingSlot.clear()
  }catch(e){lastReceipt.value=null;error.value=e.message+'。请先核对回执。'}
  finally{busy.value=false}
}
function newPlan(){
  if(lastReceipt.value?.status!=='ADMITTED')return
  pendingSlot.clear()
  operation.id='';operation.fingerprint='';lastReceipt.value=null;blocked.value=false;message.value=''
}
onMounted(()=>{if(store.credentials?.configured)loadScope();if(operation.id)inspectBeforeRetry()})
onUnmounted(()=>{cancelBulk();clearTimeout(directorySearchTimer);clearTimeout(fieldSearchTimer);settingsGeneration++;directoryGeneration++;fieldGeneration++;settingsAbort?.abort();directoryAbort?.abort();fieldAbort?.abort()})
</script>
<template>
  <DiagnosticPending/>
  <StatePanel title="明确 Field ID 的字段预研" :error="''" :empty="false">
    <p class="notice">此入口与 Regular 研究独立：仅 Delay 1；按现有字段定义 SHA-256 精确冻结，每个 Dataset 独立排队，与普通研究共享账户的 8 个回测槽位。可选择当前 Dataset 的 1–100 个 Field；切换 Dataset 或 Category 会清空已选字段。程序按探针计划计算内部上限，最多 1200 条诊断表达式；实际提交量会随目录证据和缓存减少。所有真实 Simulation 必须在最后一步明确授权。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">需要先配置 BRAIN 凭证以读取平台目录及执行受管诊断。</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="settingsLoading || directoryLoading" class="notice">正在核验当前范围目录…</p>
    <div class="prestudy-browser">
      <section class="prestudy-step" aria-labelledby="prestudy-scope-title">
        <h3 id="prestudy-scope-title">1. 研究范围</h3>
        <ScopePicker v-model="scope" :scopes="settings?.scopes || []" :disabled="settingsLoading || directoryLoading || busy || !store.credentials?.configured" />
        <p v-if="scope.delay==='0'" class="prestudy-hint warn-text">字段预研仅支持 Delay 1，请选择 D1。</p>
      </section>
      <section class="prestudy-step" aria-labelledby="prestudy-dataset-title">
        <h3 id="prestudy-dataset-title">2. 选择 Dataset</h3>
        <div class="prestudy-dataset-filters">
          <SelectField label="Category" :model-value="category"
            :disabled="!categories.length || directoryLoading || busy" @change="changeCategory($event)"
            empty-label="全部 Category" filterable>
            <ElOption v-for="item in categories" :key="item.id" :value="item.id" :label="item.name || item.id" />
          </SelectField>
          <label>搜索 Dataset<ElInput :model-value="directorySearch" @update:model-value="changeDirectorySearch($event)" type="search" clearable maxlength="200" placeholder="Dataset ID / 名称" :disabled="!directory?.complete || busy" /></label>
          <SelectField label="Dataset" :model-value="dataset"
            :disabled="directoryLoading || !directory?.complete || busy" @change="selectDataset($event)"
            clearable value-on-clear="" placeholder="选择待浏览 Dataset">
            <ElOption v-for="row in datasetOptions" :key="row.id" :value="row.id" :label="[row.id,row.name].filter(Boolean).join(' · ')" />
          </SelectField>
        </div>
        <div v-if="directory" class="prestudy-directory-footer">
          <PaginationControls :result="directory" :page-size="directoryPageSize" :busy="directoryLoading || busy" :sizes="[20,50,100]" @page="changeDirectoryPage" @size="changeDirectoryPageSize" />
          <p class="prestudy-directory-meta muted">
            目录来源：{{ directory.cache_status || '未知' }}<span class="prestudy-meta-divider"> · </span>更新时间：<time v-if="directory.observed_at" :datetime="directory.observed_at">{{ directory.observed_at }}</time><span v-else>未知</span>
          </p>
        </div>
        <ElButton v-if="!directory && validScope && !directoryLoading && error" @click="loadDirectory({page:1})">重新读取 Dataset 目录</ElButton>
        <p v-if="directory?.complete===false" class="prestudy-hint warn-text">Dataset 目录不完整；缺少 {{ directory.missing_universes?.join('、') || '未知' }}，禁止提交预研。</p>
      </section>
      <section class="prestudy-step" aria-labelledby="prestudy-field-title">
        <h3 id="prestudy-field-title">3. 查询并选择字段</h3>
        <form class="prestudy-field-filters" @submit.prevent="queryFields()">
          <label>搜索字段<ElInput :model-value="q" @update:model-value="changeFieldSearch($event)" type="search" clearable maxlength="200" placeholder="Field ID / 描述" :disabled="!dataset || busy" /></label>
          <ElButton native-type="submit" :disabled="!dataset || !validScope || !directory?.complete || directoryLoading || loadingFields || busy">{{fieldFilters.platform_filter?'应用平台筛选':'查询字段'}}</ElButton>
          <ElButton :disabled="!dataset||!validScope||!directory?.complete||directoryLoading||loadingFields||bulkBusy||busy" @click="queryFields({refresh:true})">刷新平台字段目录</ElButton>
        </form>
        <FieldFilters v-if="dataset" :allow-platform="settings?.native_field_filter===true" :model-value="fieldFilters" :disabled="busy" @update:model-value="changeFieldFilters" @clear="clearFieldFilters"/>
        <p v-if="!dataset" class="prestudy-hint muted">选择 Dataset 后自动读取字段目录；切换 Dataset 或 Category 会清空原选择。</p>
        <ElAlert v-if="fieldError" type="error" :closable="false" show-icon :title="fieldError" />
        <p v-if="loadingFields" class="prestudy-hint muted" role="status">正在读取 {{ dataset }} 字段目录…</p>
      </section>
    </div>
    <BulkSelection v-if="fields" :keys="eligibleKeys" :selected="currentKeys" :limit="100" :busy="busy||bulkBusy||loadingFields" all-results @select-page="applyFields(eligibleRows)" @select-all="selectAllFields" @deselect-page="deselectPage" @clear="clearSelection"/>
    <p v-if="bulkBusy" class="notice" role="status">正在核对全部匹配字段…</p>
    <ElAlert v-if="bulkError" type="error" :closable="false" show-icon :title="bulkError" />
    <div v-if="fields" class="prestudy-field-results">
      <p v-if="fields?.filter_metadata_missing&&Object.keys(fields.filter_metadata_missing).length" class="notice warn-text" role="status">当前目录缺少已启用条件的原始元数据：<span v-for="(count,key) in fields.filter_metadata_missing" :key="key">{{key}} {{count}} 条；</span>这些字段已排除，结果不等于平台实时筛选结果。</p>
      <p v-if="!rows.length" class="notice">{{ dataset }} 没有匹配当前搜索条件的字段。</p>
      <p v-if="fields.filter_source==='platform'" class="notice">筛选来源：BRAIN 原生查询 · {{fields.filter_cache_status}} · {{fields.filter_observed_at}}。展示元数据来自该平台筛选结果，字段定义及指纹仍来自完整目录快照。</p>
      <div class="prestudy-field-summary">
        <span>Dataset <strong>{{ fields.partition_dataset_id }}</strong></span>
        <span>匹配字段 <strong>{{ fields.partition_total ?? fields.total ?? '未知' }}</strong></span>
        <span>分区可预研字段 <strong>{{ fields.prestudy_field_count ?? '未知' }}</strong></span>
        <span>本页 <strong>{{ rows.length }}</strong></span>
      </div>
      <p class="notice">目录来源：{{ fields.cache_status || '未知' }} · 观测时间：{{ fields.observed_at || '未知' }} · 快照 {{ fields.snapshot_sha256?.slice(0,12) || '未知' }}。展示元数据来自{{fields.metadata_source==='platform_filter'?'平台筛选快照':'完整目录快照'}}，并非实时统计；未知值不会当作 0。仅完整定义摘要、MATRIX/VECTOR 字段可以勾选。</p>
      <p v-if="fields.pyramid_multiplier_missing_count>0" class="notice warn-text">当前匹配结果中 {{fields.pyramid_multiplier_missing_count}} 个字段缺少有效的 pyramidMultiplier。可点击「刷新平台字段目录」更新证据；若刷新后仍缺失，则平台响应未提供有效值，不使用默认倍数。</p>
      <div class="scroll prestudy-field-scroll" tabindex="0" role="region" aria-label="字段元数据列表">
      <table class="prestudy-field-table"><thead><tr><th class="prestudy-select-column" scope="col">选择</th><th class="prestudy-id-column" scope="col">Field ID</th><th v-for="column in fieldMetadataColumns" :key="column.key" scope="col">{{column.label}}</th><th>描述</th><th>定义摘要</th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.id">
          <td class="prestudy-select-column">
            <ElCheckbox
              :model-value="selectedForCurrent[row.id]===row.definition_sha256"
              :disabled="!['MATRIX','VECTOR'].includes(row.type) || !row.prestudy_eligible || !/^[0-9a-f]{64}$/.test(row.definition_sha256 || '') || busy || bulkBusy || loadingFields || (selectedCount>=100&&!selectedForCurrent[row.id])"
              :aria-label="'选择字段 '+row.id" @change="toggleField(row)" />
          </td>
          <td class="mono prestudy-field-id prestudy-id-column">{{ row.id }}</td>
          <td v-for="column in fieldMetadataColumns" :key="column.key" :class="column.class">{{fieldMetadataLabel(row,column.key)}}</td>
          <td class="wrap prestudy-description">{{ row.description || '字段描述缺失' }}
            <ElTag v-if="selectedForCurrent[row.id] && selectedForCurrent[row.id]!==row.definition_sha256" type="warning" round>原选字段定义已变更，须重新确认</ElTag>
          </td>
          <td class="mono">{{ row.definition_sha256?.slice(0,12) || '未知' }}</td>
        </tr></tbody></table>
      </div>
      <div class="form-row">
        <ElButton :disabled="page<=0 || bulkBusy || loadingFields" @click="queryFields({cursor:cursors[page-1],number:page-1})">上一页</ElButton>
        <span>第 {{ page+1 }} 页<template v-if="Number.isInteger(fields.partition_total)"> / {{ Math.max(1,Math.ceil(fields.partition_total/25)) }} 页</template> · 当前分区 {{ fields.partition_dataset_id }}</span>
        <ElButton :disabled="!fields.next_cursor || bulkBusy || loadingFields" @click="queryFields({cursor:fields.next_cursor,number:page+1})">下一页</ElButton>
      </div>
    </div>
    <h3 class="subheading">已选择 {{ selectedCount }} 个明确字段 / {{ groups.length }} 个 Dataset</h3>
    <p v-if="selectedCount" class="notice">已选字段 {{ selectedCount }} 个；每字段有六个诊断维度、最多 12 条候选表达式。首轮每维一条最多 {{ firstPassEstimate }} 条，完整模板最多 {{ fullTemplateEstimate }} 条。目录证据、缓存命中和不支持的模板会减少实际提交量；未取得的观测仍显示未测状态。</p>
    <div class="form-row">
      <SelectField label="每个 Dataset 的回测槽位" v-model="simulationSlots" :disabled="busy||blocked">
        <ElOption v-for="n in 8" :key="n" :value="n" :label="n" />
      </SelectField>
      <label>诊断表达式总预算（可选）
        <ElInput v-model.number="budgetCap" type="number" :min="groups.length||1" :max="fullTemplateEstimate||1" step="1" :disabled="busy||blocked||!selectedCount" placeholder="默认完整模板上限" />
      </label>
      <ElButton v-if="!fields" :disabled="busy||bulkBusy||!selectedCount" @click="clearSelection">清空选择</ElButton>
    </div>
    <ElAlert v-if="store.errors.slots" type="warning" :closable="false" show-icon :title="store.errors.slots"/>
    <CapacitySummary :capacity="store.errors.slots?null:store.slots" :loading="store.loading"/>
    <p class="prestudy-hint">每槽同时处理一组，每组最多 8 条表达式。配额不足时任务排队，任一组完成后自动接续。</p>
    <p v-if="budgetPreview" class="notice">本次总上限 {{ budgetPreview.total }} 条。按 Dataset ID 顺序轮流分配，达到各组模板上限后跳过；预算不足的诊断维度仍为未测，未使用预算不自动跨任务转移。</p>
    <div v-for="[datasetId,items] in groups" :key="datasetId" class="prestudy-group">
      <strong>{{ datasetId }} · {{ Object.keys(items).length }} 个字段 · 预算 {{ budgetPreview?.limits[datasetId] ?? "待确认" }}</strong>
      <OnDemandDetails label="查看字段 pin"><p v-for="(digest,id) in items" :key="id" class="mono">{{ id }} · {{ digest.slice(0,12) }}</p></OnDemandDetails>
    </div>
    <p v-if="payloadPreview.error" class="notice warn-text">请求暂不可提交：{{ payloadPreview.error }}</p>
    <OnDemandDetails v-else label="查看完整预研请求（未附 operation_id）"><pre class="detail">{{ JSON.stringify(payloadPreview,null,2) }}</pre></OnDemandDetails>
    <StickyActionBar label="字段预研授权操作栏">
      <template #summary>
        <span>当前勾选 <strong>{{ selectedCount }}</strong> 字段 · <strong>{{ groups.length }}</strong> Dataset</span>
        <span v-if="budgetPreview" class="muted">· 总上限 {{ budgetPreview.total }} 条</span>
        <span v-else-if="selectedCount" class="muted">· 完整模板最多 {{ fullTemplateEstimate }} 条</span>
      </template>
      <ElButton type="primary" :disabled="busy || bulkBusy || blocked || directoryLoading || !!payloadPreview.error || !directory?.complete || !validScope || !store.credentials?.configured" @click="submit">明确授权并启动真实字段诊断</ElButton>
      <ElButton v-if="blocked" :disabled="store.loading" @click="inspectBeforeRetry">核对回执</ElButton>
      <ElButton v-if="remaining.length" :disabled="busy" @click="continueAdmission">继续受理未登记目标</ElButton>
      <ElButton v-if="lastReceipt?.status==='ADMITTED'" :disabled="busy" @click="newPlan">准备新计划</ElButton>
      <RouterLink to="/tasks">查看任务监督器与 Simulation 回执</RouterLink>
    </StickyActionBar>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <template v-for="target in lastReceipt?.tasks" :key="target.operation_id">
      <p v-if="!target.accepted" class="warn-text">{{ target.dataset_id }} 尚未登记 · {{target.reason}}
        {{target.can_continue ? '可确认后继续受理' : '请核对原计划，当前不能继续受理'}}</p>
      <OnDemandDetails v-if="target.observations?.length" :label="target.dataset_id+' · 原执行与当前复用情况'">
        <p v-for="observation in target.observations" :key="observation.condition_sha">
          {{observation.field_id}} / {{observation.dimension}} · 原执行 {{statusText(observation.status)}}
          · {{reasonText(observation.current_reason)}}
        </p>
      </OnDemandDetails>
    </template>
    <OnDemandDetails v-if="lastReceipt" label="已有服务端受理回执"><pre class="detail">{{ JSON.stringify(lastReceipt,null,2) }}</pre></OnDemandDetails>
  </StatePanel>
</template>
