<script setup>
import { ElAlert, ElButton, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { catalogSettings, catalogDatasetPage } from '../../shared/api/catalog.js'
import { publishedDirections, publishedAssets, knowledgeHistory } from '../../shared/api/intelligence.js'
import { exactScope } from '../../shared/catalog/scope.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import CognitionLaunchPanel from '../cognition/CognitionLaunchPanel.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import './intelligence.css'

const store=useWorkbenchStore()
const settings=ref(null),scope=ref({region:'',delay:'',universe:''}),directory=ref(null),dataset=ref('')
const directoryPage=ref(1),directoryPageSize=ref(20),directorySearch=ref(''),datasetOptionCache=new Map()
let directorySearchTimer=null
const settingsError=ref(''),catalogError=ref(''),readError=ref('')
const readingSettings=ref(false),readingCatalog=ref(false),reading=ref(false)
const props=defineProps({initialMode:{type:String,default:'directions'}})
const mode=ref(props.initialMode),results=ref(null),history=ref(null),historyId=ref(''),historyView=ref('versions'),historyOffset=ref(0)
const cursorHistory=ref([null]),page=ref(0)
const cognitionTarget=ref(null),cognitionNotice=ref('')
let settingsGen=0,dirGen=0,readGen=0,settingsAbort=null,dirAbort=null,readAbort=null
const validScope=computed(()=>exactScope(scope.value,settings.value?.scopes))
const datasets=computed(()=>directory.value?.complete ? directory.value.items||[] : [])
const datasetOptions=computed(()=>{const rows=[...datasets.value];const selected=datasetOptionCache.get(dataset.value);if(selected&&!rows.some(row=>row.id===selected.id))rows.unshift(selected);return rows})
const ready=computed(()=>validScope.value && directory.value?.complete===true && !!dataset.value && datasetOptionCache.has(dataset.value))
const modeLabel=computed(()=>({directions:'研究方向',research_method:'研究方法',signal_pattern:'信号模式'})[mode.value])
function clearResults(){
  readGen++;readAbort?.abort();results.value=null;history.value=null;readError.value=''
  page.value=0;cursorHistory.value=[null];reading.value=false
}
async function loadSettings(){
  if(!store.credentials?.configured)return
  const current=++settingsGen;settingsAbort?.abort();settingsAbort=new AbortController()
  readingSettings.value=true;settingsError.value=''
  try{
    const result=await catalogSettings({signal:settingsAbort.signal})
    if(current===settingsGen){settings.value=result;if(!exactScope(scope.value,result.scopes))scope.value={region:'',delay:'',universe:''}}
  }catch(e){if(current===settingsGen && e.name!=='AbortError'){settings.value=null;settingsError.value=e.message}}
  finally{if(current===settingsGen)readingSettings.value=false}
}
async function loadDirectory({page=1,reset=false}={}){
  const current=++dirGen;dirAbort?.abort();dirAbort=new AbortController()
  clearTimeout(directorySearchTimer)
  if(reset){directory.value=null;dataset.value='';datasetOptionCache.clear();directoryPage.value=1;clearResults()}
  catalogError.value=''
  if(!validScope.value || !store.credentials?.configured){readingCatalog.value=false;return}
  readingCatalog.value=true
  try{
    const result=await catalogDatasetPage(scope.value,{signal:dirAbort.signal,page,pageSize:directoryPageSize.value,q:directorySearch.value,direction:'asc'})
    if(current===dirGen){
      if(!result.complete||directory.value?.catalog_version!==result.catalog_version){
        if(dataset.value)catalogError.value='目录已变化，请重新选择 Dataset 并核对研究知识。'
        dataset.value='';datasetOptionCache.clear();cognitionTarget.value=null;clearResults()
      }
      directory.value=result;directoryPage.value=result.page
      if(result.complete)for(const row of result.items)datasetOptionCache.set(row.id,row)
    }
  }catch(e){if(current===dirGen && e.name!=='AbortError'){
    directory.value=null;dataset.value='';datasetOptionCache.clear();cognitionTarget.value=null;clearResults();catalogError.value=e.message
  }}
  finally{if(current===dirGen)readingCatalog.value=false}
}
function changeDirectoryPage(page){
  if(readingCatalog.value||!Number.isInteger(page)||page<1||page>(directory.value?.total_pages||1))return
  loadDirectory({page})
}
function changeDirectoryPageSize(size){
  if(readingCatalog.value)return
  directoryPageSize.value=size;changeDirectoryPage(1)
}
watch(scope,()=>loadDirectory({page:1,reset:true}))
watch(directorySearch,()=>{clearTimeout(directorySearchTimer);directorySearchTimer=setTimeout(()=>loadDirectory({page:1}),250)})
watch(scope,()=>{cognitionTarget.value=null})
watch(dataset,clearResults)
watch(dataset,()=>{cognitionTarget.value=null})
watch(mode,clearResults)
watch(()=>store.credentials?.configured,enabled=>{
  if(enabled)loadSettings()
  else {settingsGen++;dirGen++;readGen++;settingsAbort?.abort();dirAbort?.abort();readAbort?.abort();settings.value=null;directory.value=null;dataset.value='';datasetOptionCache.clear();cognitionTarget.value=null;clearResults()}
})
async function load(after=null,nextPage=0) {
  if(!ready.value || reading.value)return
  const current=++readGen;readAbort?.abort();readAbort=new AbortController()
  reading.value=true;readError.value='';history.value=null
  try{
    const result=mode.value==='directions'
      ?await publishedDirections(scope.value,dataset.value,after,{signal:readAbort.signal})
      :await publishedAssets(scope.value,dataset.value,mode.value,after,{signal:readAbort.signal})
    if(current===readGen){
      results.value=result;page.value=nextPage
      cursorHistory.value=[...cursorHistory.value.slice(0,nextPage),after]
      if(result.next_cursor)cursorHistory.value[nextPage+1]=result.next_cursor
    }
  }catch(e){if(current===readGen && e.name!=='AbortError'){results.value=null;readError.value=e.message}}
  finally{if(current===readGen)reading.value=false}
}
function next(){
  if(results.value?.next_cursor)load(results.value.next_cursor,page.value+1)
}
function previous(){
  if(page.value>0)load(cursorHistory.value[page.value-1],page.value-1)
}
async function loadHistory(id='',view='versions',offset=0){
  if(!ready.value)return
  const current=++readGen;readAbort?.abort();readAbort=new AbortController()
  reading.value=true;readError.value=''
  try{
    const result=await knowledgeHistory(scope.value,dataset.value,{directionId:id,view,offset,signal:readAbort.signal})
    if(current===readGen){
      history.value=result;historyId.value=id;historyView.value=view;historyOffset.value=offset
    }
  }catch(e){if(current===readGen && e.name!=='AbortError')readError.value=e.message}
  finally{if(current===readGen)reading.value=false}
}
function openResearchCognition(){if(!ready.value||!store.credentials?.configured||cognitionTarget.value)return;cognitionTarget.value={dataset_id:dataset.value};cognitionNotice.value=''}
function cognitionStarted(result){cognitionNotice.value='研究认知任务已受理：'+result.task_id+'。任务状态、停止与恢复请在任务监督器中核对。';cognitionTarget.value=null}
function label(value){return value===undefined||value===null||value===''?'—':String(value)}
onMounted(()=>{if(store.credentials?.configured)loadSettings()})
onUnmounted(()=>{clearTimeout(directorySearchTimer);settingsGen++;dirGen++;readGen++;settingsAbort?.abort();dirAbort?.abort();readAbort?.abort()})
</script>
<template>
  <StatePanel title="选择研究范围和数据集">
    <p>选择范围与数据集后查询已发布的研究知识。研究假设仍需回测验证。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">需要本地 BRAIN 凭证和当前账号的有效目录证据；请先在“系统管理”中配置。</p>
    <ElAlert v-if="settingsError" type="error" :closable="false" show-icon :title="settingsError" />
    <p v-if="readingSettings" class="notice">正在读取有效平台范围…</p>
    <ScopePicker v-model="scope" :scopes="settings?.scopes || []" :disabled="!store.credentials?.configured || readingSettings" />
    <ElAlert v-if="catalogError" type="error" :closable="false" show-icon :title="catalogError" />
    <p v-if="readingCatalog" class="notice">正在核对 Dataset 所属范围…</p>
    <p v-if="directory?.complete===false" class="notice warn-text">Dataset 目录不完整：{{ directory.missing_universes?.join('、') || '原因未知' }}；不可使用不完整目录的研究方向。</p>
    <div class="form-row">
      <label>搜索 Dataset<ElInput v-model="directorySearch" type="search" clearable maxlength="200" placeholder="Dataset ID / 名称" :disabled="!directory?.complete" /></label>
      <SelectField label="Dataset" v-model="dataset"
        :disabled="readingCatalog || !directory?.complete"
        clearable value-on-clear="" placeholder="请选择当前范围 Dataset">
        <ElOption v-for="row in datasetOptions" :key="row.id" :value="row.id" :label="[row.id,row.name].filter(Boolean).join(' · ')" />
      </SelectField>
      <SelectField label="资产类型" v-model="mode">
        <ElOption value="directions" label="研究方向" />
        <ElOption value="research_method" label="研究方法" />
        <ElOption value="signal_pattern" label="信号模式" />
      </SelectField>
      <ElButton type="primary" :disabled="!ready || reading" @click="load()">查询已发布知识</ElButton>
      <ElButton :disabled="!ready || reading || Boolean(cognitionTarget)" @click="openResearchCognition()">启动独立研究认知</ElButton>
    </div>
    <PaginationControls v-if="directory" :result="directory" :page-size="directoryPageSize" :busy="readingCatalog" :sizes="[20,50,100]" @page="changeDirectoryPage" @size="changeDirectoryPageSize" />
    <p v-if="cognitionNotice" class="notice" role="status">{{ cognitionNotice }}</p>
    <p v-if="directory">目录来源 {{directory.cache_status || '未知'}} · 观测时间 {{directory.observed_at || '未知'}}</p>
  </StatePanel>
  <CognitionLaunchPanel v-if="cognitionTarget" :key="['research',scope.region,scope.delay,scope.universe,cognitionTarget.dataset_id].join(':')" :scope="scope" :target="cognitionTarget" workflow="research_cognition" @started="cognitionStarted" @cancel="cognitionTarget=null" />
  <StatePanel v-if="results||readError||reading" :title="modeLabel+'查询结果'">
    <ElAlert v-if="readError" type="error" :closable="false" show-icon :title="readError" />
    <p v-if="reading" class="notice">正在核对当前版本与原始字段目录证据…</p>
    <template v-if="results">
      <p class="notice">本页扫描 {{ results.scanned }} 项 · 无法核验 {{ results.unavailable_records }} 项 · {{ results.consistency || '扫描一致性未知' }}。后续页可能与本页来自不同时间，不代表完整知识库快照。</p>
      <p v-if="!results.items.length" class="notice">本页没有匹配的已发布知识；继续扫描可读取后续知识。</p>
      <article v-for="row in results.items" :key="row.direction_id||row.id||row.sha256" class="intelligence-item">
        <OnDemandDetails :label="(row.direction?.name || row.asset?.name || row.direction_id || row.id) + ' · ' + (row.status || '状态未知') + ' · ' + (row.sha256?.slice(0,12) || '缺少版本')">
          <div v-if="mode==='directions'">
            <p>经济机制：{{ label(row.direction?.mechanism) }}</p>
            <p>研究假设：{{ label(row.direction?.hypothesis) }}</p>
            <p>证伪条件：{{ label(row.direction?.falsification) }}</p>
            <div v-for="(role,i) in row.direction?.field_roles || []" :key="i" class="muted">
              字段角色 {{ role.role }} · {{ role.information_type || '信息类型未知' }} · {{ role.candidate_fields?.join('、') || '待补' }}
            </div>
            <p class="notice">方法：{{ row.direction?.methods?.join('、') || '未声明' }} · 执行资格 {{ label(row.direction?.execution_status) }}</p>
            <ElButton :disabled="reading" @click="loadHistory(row.direction_id)">查看历史证据</ElButton>
          </div>
          <template v-else><p>执行资格：{{ label(row.asset?.execution_status) }} · 证据类型 {{ label(row.asset?.evidence_kind) }}</p><pre class="detail">{{ JSON.stringify(row.asset,null,2) }}</pre></template>
        </OnDemandDetails>
      </article>
      <div class="form-row">
        <ElButton :disabled="page<=0 || reading" @click="previous">上一页</ElButton>
        <span>扫描页 {{ page+1 }}</span>
        <ElButton :disabled="!results.next_cursor || reading" @click="next">继续扫描</ElButton>
      </div>
    </template>
  </StatePanel>
  <StatePanel v-if="history" title="历史与冲突 · 证据校验" :error="''" :empty="false">
    <div class="form-row">
      <ElButton :disabled="reading" @click="loadHistory(historyId,'versions',0)">版本历史</ElButton>
      <ElButton :disabled="reading" @click="loadHistory(historyId,'conflicts',0)">发布冲突</ElButton>
      <span>目标 {{ historyId || 'Dataset 画像' }} · {{ historyView }} · 共 {{ history.total ?? '未知' }} 条</span>
    </div>
    <div class="scroll"><table>
      <thead><tr><th>记录 / 版本</th><th>平台证据状态</th><th>当前</th><th>来源 / 冲突</th></tr></thead>
      <tbody><tr v-for="(row,index) in history.items" :key="row.sha256 || index">
        <td class="mono">{{ row.sha256?.slice(0,16) || '未知' }}</td>
        <td>{{ row.evidence_status || '未核验' }}</td><td>{{ row.current===true?'当前':row.current===false?'历史':'不适用' }}</td>
        <td>{{ row.producer || row.proposed?.slice(0,12) || '—' }}</td>
      </tr></tbody></table></div>
    <div class="form-row">
      <ElButton :disabled="historyOffset===0 || reading" @click="loadHistory(historyId,historyView,Math.max(0,historyOffset-25))">上一页</ElButton>
      <ElButton :disabled="history.next_offset===null || reading" @click="loadHistory(historyId,historyView,history.next_offset)">下一页</ElButton>
    </div>
  </StatePanel>
</template>
