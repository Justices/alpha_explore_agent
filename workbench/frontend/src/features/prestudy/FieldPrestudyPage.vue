<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { catalogSettings, catalogDatasets, catalogFields } from '../../shared/api/catalog.js'
import { issueFieldPrestudy } from '../../shared/api/prestudy.js'
import { exactScope } from '../../shared/catalog/scope.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { makePrestudyRequest, prestudySelectionCount } from './prestudy.js'
import './prestudy.css'

const store=useWorkbenchStore()
const scope=ref({region:'',delay:'',universe:''}),settings=ref(null),directory=ref(null),dataset=ref('')
const selection=ref({}),budgets=reactive({}),budgetTotal=ref('24')
const fields=ref(null),cursors=ref([null]),page=ref(0),q=ref('')
const settingsLoading=ref(false),directoryLoading=ref(false),loadingFields=ref(false),busy=ref(false)
const error=ref(''),fieldError=ref(''),message=ref(''),lastReceipt=ref(null),blocked=ref(false)
let settingsGeneration=0,directoryGeneration=0,fieldGeneration=0,settingsAbort=null,directoryAbort=null,fieldAbort=null
const operation={fingerprint:'',id:''}
const validScope=computed(()=>exactScope(scope.value,settings.value?.scopes)&&String(scope.value.delay)==='1')
const datasets=computed(()=>directory.value?.complete?directory.value.datasets:[])
const selectedCount=computed(()=>prestudySelectionCount(selection.value))
const groups=computed(()=>Object.entries(selection.value).filter(([,items])=>Object.keys(items||{}).length).sort(([a],[b])=>a.localeCompare(b)))
const selectedForCurrent=computed(()=>selection.value[dataset.value]||{})
const rows=computed(()=>fields.value?.items||[])
const payloadPreview=computed(()=>{
  try{return makePrestudyRequest(scope.value,selection.value,budgets,budgetTotal.value)}
  catch(e){return {error:e.message}}
})
function clearFields(){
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
async function loadDirectory(){
  const gen=++directoryGeneration;directoryAbort?.abort();directoryAbort=new AbortController()
  directory.value=null;dataset.value='';selection.value={}
  for(const key of Object.keys(budgets))delete budgets[key]
  clearFields()
  if(!validScope.value||!store.credentials?.configured)return
  directoryLoading.value=true;error.value=''
  try{
    const response=await catalogDatasets(scope.value,{signal:directoryAbort.signal})
    if(gen===directoryGeneration)directory.value=response
  }catch(e){if(gen===directoryGeneration&&e.name!=='AbortError')error.value=e.message}
  finally{if(gen===directoryGeneration)directoryLoading.value=false}
}
watch(scope,loadDirectory)
watch(dataset,()=>{q.value='';clearFields()})
watch(q,clearFields)
watch(()=>store.credentials?.configured,v=>{
  if(v)loadScope()
  else {settingsGeneration++;directoryGeneration++;fieldGeneration++;settingsAbort?.abort();directoryAbort?.abort();fieldAbort?.abort();settings.value=null;directory.value=null;selection.value={};clearFields();settingsLoading.value=false;directoryLoading.value=false}
})
async function queryFields({cursor=null,number=0}={}){
  if(!validScope.value||!dataset.value||directory.value?.complete!==true)return
  const gen=++fieldGeneration;fieldAbort?.abort();fieldAbort=new AbortController()
  loadingFields.value=true;fieldError.value=''
  try{
    const result=await catalogFields(scope.value,{
      datasetId:dataset.value,q:q.value.trim(),cursor,pageSize:25,signal:fieldAbort.signal
    })
    if(gen!==fieldGeneration)return
    fields.value=result;page.value=number
    cursors.value=[...cursors.value.slice(0,number),cursor]
    if(result.next_cursor)cursors.value[number+1]=result.next_cursor
  }catch(e){if(gen===fieldGeneration&&e.name!=='AbortError'){fields.value=null;fieldError.value=e.message}}
  finally{if(gen===fieldGeneration)loadingFields.value=false}
}
function toggleField(item) {
  if(busy.value||!/^[0-9a-f]{64}$/.test(item.definition_sha256||'')||!['MATRIX','VECTOR'].includes(item.type))return
  const existing=selection.value[dataset.value]||{}
  const update={...existing}
  if(update[item.id]===item.definition_sha256) delete update[item.id]
  else update[item.id]=item.definition_sha256
  const next={...selection.value}
  if(Object.keys(update).length)next[dataset.value]=update
  else delete next[dataset.value]
  if(!Object.hasOwn(budgets,dataset.value)&&Object.keys(next).length===1)budgets[dataset.value]=budgetTotal.value
  selection.value=next
}
function clearSelection(){selection.value={};for(const key of Object.keys(budgets))delete budgets[key]}
function retryPage(){queryFields({cursor:cursors.value[page.value],number:page.value})}
function operationRequest(body){
  const fingerprint=JSON.stringify(body)
  if(operation.fingerprint!==fingerprint){operation.fingerprint=fingerprint;operation.id=crypto.randomUUID().replaceAll('-','')}
  return {...body,operation_id:operation.id}
}
async function submit(){
  if(busy.value||blocked.value||!store.credentials?.configured||!validScope.value||directory.value?.complete!==true)return
  let request
  try{request=makePrestudyRequest(scope.value,selection.value,budgets,budgetTotal.value)}
  catch(e){error.value=e.message;return}
  if(!window.confirm('明确授权：为 '+selectedCount.value+' 个字段执行至多 '+request.max_simulations_total+' 条 BRAIN 真实诊断 Simulation？本操作不调用研究模型、不自动生成候选、不提交 Alpha。确认已核对冻结字段摘要、各 Dataset 预算与账号槽位？'))return
  busy.value=true;error.value='';message.value=''
  try{
    const result=await issueFieldPrestudy(operationRequest(request))
    lastReceipt.value=result
    message.value='平台操作已交由本地任务监督器处理：'+result.status+'（'+result.tasks.length+' 个 Dataset 分组）；是否完成以任务回读为准。'
    blocked.value=result.status!=='PARTIAL'
    await store.refresh()
  }catch(e){
    error.value=e.message+'。请求可能已受理，先核对任务与原 operation_id，不要直接重复提交。'
    blocked.value=true
  }finally{busy.value=false}
}
async function inspectBeforeRetry(){
  await store.refresh()
  blocked.value=false
  error.value='已刷新任务状态；重试相同字段与预算时复用原 operation_id。若未知 Simulation 已发送，应先人工核对。'
}
onMounted(()=>{if(store.credentials?.configured)loadScope()})
onUnmounted(()=>{settingsGeneration++;directoryGeneration++;fieldGeneration++;settingsAbort?.abort();directoryAbort?.abort();fieldAbort?.abort()})
</script>
<template>
  <StatePanel title="明确 Field ID 的跨 Dataset 预研" :error="''" :empty="false">
    <p class="notice">此入口与 Regular 研究独立：仅 Delay 1；按现有字段定义 SHA-256 精确冻结，每 Dataset 独立单槽任务。可跨 Dataset 选择 1–100 个 Field、最多 16 个 Dataset、总计不超过 1200 条诊断表达式。所有真实 Simulation 必须在最后一步明确授权。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">需要先配置 BRAIN 凭证以读取平台目录及执行受管诊断。</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="settingsLoading || directoryLoading" class="notice">正在核验当前范围目录…</p>
    <ScopePicker v-model="scope" :scopes="settings?.scopes || []" :disabled="settingsLoading || directoryLoading || !store.credentials?.configured" />
    <p v-if="scope.delay==='0'" class="notice warn-text">Delay 0 可用于浏览，但字段实测仍只能使用 Delay 1。</p>
    <p v-if="directory?.complete===false" class="notice warn-text">Dataset 目录不完整；缺少 {{ directory.missing_universes?.join('、') || '未知' }}，禁止提交预研。</p>
    <div class="prestudy-actions">
      <label>Dataset
        <select v-model="dataset" :disabled="!directory?.complete">
          <option value="">选择待浏览 Dataset</option>
          <option v-for="row in datasets" :key="row.id" :value="row.id">{{ row.id }} · {{ row.name }}</option>
        </select>
      </label>
      <label>搜索字段<input v-model="q" type="search" maxlength="200" placeholder="Field ID / 描述" :disabled="!dataset" /></label>
      <button type="button" :disabled="!dataset || loadingFields" @click="queryFields()">读取字段目录</button>
      <span class="muted">目录 {{ directory?.cache_status || '未知' }} · {{ directory?.observed_at || '未知时间' }}</span>
    </div>
    <p v-if="fieldError" class="notice error">{{ fieldError }}</p>
    <p v-if="loadingFields" class="notice">正在读取当前 Dataset 字段分区…</p>
    <div v-if="fields" class="scroll">
      <p class="notice">当前快照 {{ fields.snapshot_sha256?.slice(0,12) || '未知' }} · 字段目录 {{ fields.cache_status || '未知' }}。仅完整定义摘要、MATRIX/VECTOR 字段可以勾选。跨页选择以当时定义指纹为准，变更由服务端拒绝，不自动替换。</p>
      <table><thead><tr><th>选择</th><th>Field ID</th><th>类型</th><th>描述</th><th>定义摘要</th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.id">
          <td>
            <input type="checkbox"
              :checked="selectedForCurrent[row.id]===row.definition_sha256"
              :disabled="!['MATRIX','VECTOR'].includes(row.type) || !row.prestudy_eligible || !/^[0-9a-f]{64}$/.test(row.definition_sha256 || '') || busy"
              :aria-label="'选择字段 '+row.id" @change="toggleField(row)" />
          </td>
          <td class="mono">{{ row.id }}</td><td>{{ row.type || '未知' }}</td>
          <td class="wrap">{{ row.description || '字段描述缺失' }}
            <span v-if="selectedForCurrent[row.id] && selectedForCurrent[row.id]!==row.definition_sha256" class="tag warn">原选字段定义已变更，须重新确认</span>
          </td>
          <td class="mono">{{ row.definition_sha256?.slice(0,12) || '未知' }}</td>
        </tr></tbody></table>
      <div class="prestudy-actions">
        <button :disabled="page<=0 || loadingFields" @click="queryFields({cursor:cursors[page-1],number:page-1})">上一页</button>
        <span>第 {{ page+1 }} 页 · 当前分区 {{ fields.partition_dataset_id }}</span>
        <button :disabled="!fields.next_cursor || loadingFields" @click="queryFields({cursor:fields.next_cursor,number:page+1})">下一页</button>
      </div>
    </div>
    <h3 class="subheading">已选择 {{ selectedCount }} 个明确字段 / {{ groups.length }} 个 Dataset</h3>
    <div class="prestudy-actions">
      <label>Simulation 总预算（1–1200）<input v-model="budgetTotal" type="number" min="1" max="1200" step="1" /></label>
      <button type="button" :disabled="busy" @click="clearSelection">清空选择</button>
    </div>
    <div v-for="[datasetId,items] in groups" :key="datasetId" class="prestudy-group">
      <strong>{{ datasetId }} · {{ Object.keys(items).length }} 个字段</strong>
      <label>该 Dataset 预算 <input v-model="budgets[datasetId]" type="number" min="1" max="1200" step="1" placeholder="必须明确分配" /></label>
      <details><summary>查看字段 pin</summary><p v-for="(digest,id) in items" :key="id" class="mono">{{ id }} · {{ digest.slice(0,12) }}</p></details>
    </div>
    <p v-if="payloadPreview.error" class="notice warn-text">请求暂不可提交：{{ payloadPreview.error }}</p>
    <details v-else><summary>查看完整预研请求（未附 operation_id）</summary><pre class="detail">{{ JSON.stringify(payloadPreview,null,2) }}</pre></details>
    <div class="prestudy-actions">
      <button class="primary" type="button" :disabled="busy || blocked || !!payloadPreview.error || !directory?.complete || !validScope || !store.credentials?.configured" @click="submit">明确授权并启动真实字段诊断</button>
      <button v-if="blocked" type="button" :disabled="store.loading" @click="inspectBeforeRetry">回读任务并人工核对</button>
      <RouterLink to="/research">查看任务监督器与 Simulation 回执</RouterLink>
    </div>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <details v-if="lastReceipt"><summary>已有服务端受理回执</summary><pre class="detail">{{ JSON.stringify(lastReceipt,null,2) }}</pre></details>
  </StatePanel>
</template>
