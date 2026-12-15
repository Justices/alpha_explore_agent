<script setup>
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, reactive, ref, toRaw, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { saveRecords,readRecordPage } from '../../shared/api/records.js'
import {readRecords} from '../../shared/api/workbench.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import FilterBar from '../../shared/ui/FilterBar.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import { assertEnvelope, mergeRecords, createManualCase, createManualAlpha, updateManualCase, caseSourceChanged, invalidateAlphaEvidence } from './records.js'
import RecordAlphaEditor from './RecordAlphaEditor.vue'
import RecordCaseEditor from './RecordCaseEditor.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './records.css'

const store=useWorkbenchStore()
const cloneRecord=value=>JSON.parse(JSON.stringify(toRaw(value)))
const snapshot=ref(null)
const ready=computed(()=>!!snapshot.value?.records&&/^"[0-9a-f]{64}"$/.test(snapshot.value?.etag||''))
const cases=computed(()=>snapshot.value?.records?.cases||[])
const alphas=computed(()=>snapshot.value?.records?.alphas||[])
const caseOptions=computed(()=>{
  const rows=[...caseRows.value]
  const selected=cases.value.find(row=>row.id===alphaForm.caseId)
  if(selected&&!rows.some(row=>row.id===selected.id))rows.unshift(selected)
  return rows
})
const caseQuery=usePagedQuery(args=>readRecordPage('cases',args),{key:'records-cases',initialDirection:'asc'})
const alphaQuery=usePagedQuery(args=>readRecordPage('alphas',args),{key:'records-alphas',initialDirection:'asc'})
const {result:casePage,items:caseRows,error:caseError,loading:caseLoading,query:caseSearch,direction:caseDirection,pageSize:caseSize,go:goCase,search:searchCase,order:orderCase,resize:resizeCase,refresh:refreshCases}=caseQuery
const {result:alphaPage,items:alphaRows,error:alphaError,loading:alphaLoading,query:alphaSearch,direction:alphaDirection,pageSize:alphaSize,go:goAlpha,search:searchAlpha,order:orderAlpha,resize:resizeAlpha,refresh:refreshAlphas}=alphaQuery
function refreshLists(){return Promise.all([refreshCases(),refreshAlphas()])}
watch(()=>store.refreshVersion,()=>{if(!caseLoading.value&&!alphaLoading.value)refreshLists()})
const busy=ref(false),error=ref(''),notice=ref(''),upload=ref(null)
const mode=ref('')
const editingAlpha=ref(null)
const editingCase=ref(null)
const editorOpen=computed(()=>!!(mode.value||editingAlpha.value||editingCase.value))
function closeEditor(){mode.value='';editingAlpha.value=null;editingCase.value=null;snapshot.value=null}
async function loadSnapshot(expected=null){
  const data=await readRecords()
  if(!/^"[0-9a-f]{64}"$/.test(data.etag||''))throw new Error('完整记录缺少有效 ETag')
  if(expected&&expected!==data.etag){await refreshLists();throw new Error('列表版本已变化，请核对最新记录后重新打开编辑')}
  snapshot.value=data
}
async function openEditor(kind,row=null){
  if(busy.value||editorOpen.value)return
  busy.value=true;error.value='';snapshot.value=null
  try{
    await loadSnapshot(row?(kind==='case'?casePage.value?.revision:alphaPage.value?.revision):null)
    if(row){
      const original=(kind==='case'?cases.value:alphas.value).find(item=>item.id===row.id)
      if(!original)throw new Error('记录已不存在，请刷新列表')
      if(kind==='case')editingCase.value=cloneRecord(original)
      else editingAlpha.value=cloneRecord(original)
    }else mode.value=kind
  }catch(e){snapshot.value=null;error.value=e.message}
  finally{busy.value=false}
}
async function resetSnapshot(){
  if(busy.value)return
  if(editorOpen.value&&!window.confirm('重新读取版本会丢弃当前未保存的编辑，确认？'))return
  closeEditor();await refreshLists()
}
const caseForm=reactive({name:'',workflow:'regular',region:'',dataset:'',category:'',delay:'1',universe:'',
  sourceId:'',sourceType:'',sourceSnapshot:'',objective:'',constraints:'',ppa:false,
  scopeEvidence:'',coverage:'',budget:''})
const alphaForm=reactive({caseId:'',name:'',alphaId:'',dataset:'',category:'',delay:'',universe:'',
  expression:'',fields:'',operators:'',operatorCount:'',idea:'',dataReason:'',operatorReason:'',
  economics:'',settings:'',receipt:'',units:''})
const selectedCase=computed(()=>caseOptions.value.find(row=>row.id===alphaForm.caseId)||cases.value.find(row=>row.id===alphaForm.caseId)||null)
watch(()=>caseForm.workflow,workflow=>{
  caseForm.delay=workflow==='regular'?'1':''
  if(workflow!=='optimization'){caseForm.sourceId='';caseForm.sourceType='';caseForm.sourceSnapshot=''}
  if(workflow!=='regular')caseForm.ppa=false
})
watch(()=>alphaForm.caseId,()=>{
  Object.assign(alphaForm,{dataset:'',category:'',delay:'',universe:'',operatorCount:''})
})

async function persist(next) {
  if (!ready.value || busy.value) throw new Error('记录尚未读取或版本不可用')
  busy.value=true;error.value='';notice.value=''
  try {
    assertEnvelope(next)
    const {body,etag}=await saveRecords(next,snapshot.value.etag)
    snapshot.value={records:next,etag}
    notice.value='服务端原子保存成功 · 研究任务 '+body.case_count+' · Alpha '+body.alpha_count
    await refreshLists()
  } catch(e) {
    // Unknown save outcome or CAS conflict: do not reuse the stale revision.
    closeEditor()
    error.value=e.message+'。记录版本已失效；请刷新后重新核对、重新编辑或重新导入。'
    throw e
  } finally { busy.value=false }
}
async function addCase(){
  try {
    await persist({...snapshot.value.records,cases:[...cases.value,createManualCase(caseForm)]})
    closeEditor()
    Object.assign(caseForm,{name:'',workflow:'regular',region:'',dataset:'',category:'',delay:'1',universe:'',sourceId:'',sourceType:'',sourceSnapshot:'',objective:'',constraints:'',ppa:false,scopeEvidence:'',coverage:'',budget:''})
  } catch(e) { if(!error.value) error.value=e.message }
}
async function addAlpha(){
  try {
    await persist({...snapshot.value.records,alphas:[...alphas.value,createManualAlpha(alphaForm,cases.value)]})
    closeEditor()
    Object.assign(alphaForm,{caseId:'',name:'',alphaId:'',dataset:'',category:'',delay:'',universe:'',expression:'',fields:'',operators:'',operatorCount:'',idea:'',dataReason:'',operatorReason:'',economics:'',settings:'',receipt:'',units:''})
  } catch(e){if(!error.value)error.value=e.message}
}

async function updateCase(fields){
  const original=cases.value.find(row=>row.id===editingCase.value?.id)
  if(!original)return
  try{
    const nextCase=updateManualCase(original,fields)
    const sourceChanged=nextCase.workflow==='optimization'&&caseSourceChanged(original,nextCase)
    const nextAlphas=sourceChanged
      ?alphas.value.map(alpha=>alpha.caseId===nextCase.id
        ?invalidateAlphaEvidence(alpha,{...cloneRecord(alpha),metrics:{...(alpha.metrics||{})}},true)
        :alpha)
      :alphas.value
    await persist({...snapshot.value.records,
      cases:cases.value.map(row=>row.id===nextCase.id?nextCase:row),
      alphas:nextAlphas})
    closeEditor()
  }catch(e){if(!error.value)error.value=e.message}
}

async function updateAlpha(next){
  try {
    await persist({...snapshot.value.records,alphas:alphas.value.map(row=>row.id===next.id?next:row)})
    closeEditor()
  } catch(e) { if(!error.value) error.value=e.message }
}
async function exportRecords(){
  if(busy.value||editorOpen.value)return
  busy.value=true;error.value=''
  try{
    await loadSnapshot()
    const blob=new Blob([JSON.stringify(snapshot.value.records,null,2)],{type:'application/json'})
    const url=URL.createObjectURL(blob)
    const a=document.createElement('a')
    a.href=url;a.download='alpha-research-workbench-v1.json';a.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }catch(e){error.value=e.message}
  finally{snapshot.value=null;busy.value=false}
}
async function importRecords(event){
  const file=event.target.files?.[0]
  event.target.value=''
  if(!file || busy.value || editorOpen.value)return
  try {
    if(file.size>5*1024*1024)throw new Error('文件超过 5 MB')
    busy.value=true;error.value=''
    await loadSnapshot()
    const incoming=assertEnvelope(JSON.parse(await file.text()))
    const merged=mergeRecords(snapshot.value.records,incoming)
    if(!window.confirm('将导入的记录与本地项目状态合并。同 ID 冲突会拒绝覆盖，服务端将完整验证。确认继续？'))return
    busy.value=false
    await persist(merged)
  } catch(e) { if(!error.value)error.value='导入失败：'+e.message }
  finally{snapshot.value=null;busy.value=false}
}
const alphaColumns=[{"key":"c0","label":"名称","required":true},{"key":"c1","label":"Alpha ID"},{"key":"c2","label":"关联任务"},{"key":"c3","label":"回测证据"},{"key":"c4","label":"操作","required":true}]
</script>
<template>
  <RecordCaseEditor v-if="editingCase" :case-record="editingCase" @save="updateCase" @cancel="closeEditor" />
  <RecordAlphaEditor v-if="editingAlpha" :alpha="editingAlpha" :case-record="cases.find(c=>c.id===editingAlpha.caseId)" @save="updateAlpha" @cancel="closeEditor" />
  <StatePanel title="手工研究记录 · 项目状态存储" :error="''" :loading="false" :empty="false">
    <p v-if="caseError||alphaError" class="notice error" role="alert">{{ caseError||alphaError }}</p>
    <p v-if="caseLoading||alphaLoading" class="notice">正在读取项目记录页…</p>
    <p class="notice">手工记录不是 Agent 的实测审核证据。此处管理 v1 JSON、完整手工研究任务/Alpha 记录及审核证据。修改表达式、设置、指标和上游审核证据时，复用原有依赖链失效规则；后端仍负责最终 schema 校验与 ETag 冲突控制。</p>
    <div class="actions records-actions">
      <button type="button" :disabled="busy||editorOpen" @click="openEditor('case')">新建手工任务</button>
      <button type="button" :disabled="busy||editorOpen||!casePage?.case_count" @click="openEditor('alpha')">新建手工 Alpha</button>
      <button type="button" :disabled="busy||editorOpen" @click="exportRecords">JSON 导出</button>
      <button type="button" :disabled="busy||editorOpen" @click="upload?.click()">JSON 合并导入</button>
      <input ref="upload" type="file" accept="application/json,.json" hidden @change="importRecords" />
      <button type="button" :disabled="busy" @click="resetSnapshot">刷新列表版本</button>
    </div>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <form v-if="mode==='case'" class="form-grid" @submit.prevent="addCase">
      <label>任务名称<input v-model="caseForm.name" required maxlength="200" /></label>
      <label>工作流
        <select v-model="caseForm.workflow">
          <option value="regular">Regular / PPA</option><option value="super">Super</option><option value="optimization">指定 Alpha 优化</option>
        </select>
      </label>
      <label>Region<input v-model="caseForm.region" :required="caseForm.workflow!=='optimization'" placeholder="USA" /></label>
      <template v-if="caseForm.workflow==='regular'">
        <label>Dataset ID（可多个，逗号分隔）<input v-model="caseForm.dataset" placeholder="analyst10, ..." /></label>
        <label>Category（可选）<input v-model="caseForm.category" /></label>
        <label>Delay（Regular 固定为 1）<input :value="1" readonly /></label>
        <label>Universe（可选）<input v-model="caseForm.universe" /></label>
        <label class="check"><input v-model="caseForm.ppa" type="checkbox" />显式 PPA Profile</label>
      </template>
      <label v-if="caseForm.workflow==='super'">Super Delay（可选）<input v-model="caseForm.delay" type="number" min="0" step="1" /></label>
      <template v-if="caseForm.workflow==='optimization'">
        <label>来源 Alpha ID<input v-model="caseForm.sourceId" required /></label>
        <label>来源类型<select v-model="caseForm.sourceType"><option value="">按来源快照核实</option><option value="regular">Regular</option><option value="super">Super</option></select></label>
        <label class="full">来源快照引用<textarea v-model="caseForm.sourceSnapshot" rows="2" /></label>
      </template>
      <label class="full">研究目标<textarea v-model="caseForm.objective" rows="2" /></label>
      <label class="full">额外硬约束（创建后锁定）<textarea v-model="caseForm.constraints" rows="2" /></label>
      <label class="full">范围证据 / Dataset 选择理由<textarea v-model="caseForm.scopeEvidence" rows="2" /></label>
      <label class="full">有效组合、已探索、未探索与未解决项<textarea v-model="caseForm.coverage" rows="2" /></label>
      <label class="full">预算、已消耗与停止原因<textarea v-model="caseForm.budget" rows="2" /></label>
      <div class="actions full"><button type="submit" class="primary" :disabled="!ready || busy">保存手工任务</button><button @click="closeEditor" type="button">取消</button></div>
    </form>
    <form v-if="mode==='alpha'" class="form-grid" @submit.prevent="addAlpha">
      <label>关联研究任务
        <select v-model="alphaForm.caseId" required>
          <option value="">请选择任务（当前 Case 页）</option><option v-for="c in caseOptions" :key="c.id" :value="c.id">{{ c.name }} / {{ c.workflow }}</option>
        </select>
      </label>
      <label>Alpha 名称<input v-model="alphaForm.name" required maxlength="200" /></label>
      <label>BRAIN Alpha ID（可选）<input v-model="alphaForm.alphaId" /></label>
      <template v-if="selectedCase?.workflow==='regular'">
        <label>有效 Dataset（可选）<input v-model="alphaForm.dataset" :placeholder="selectedCase.dataset||'继承任务范围'" /></label>
        <label>有效 Category（可选）<input v-model="alphaForm.category" :placeholder="selectedCase.category||'继承任务范围'" /></label>
        <label>有效 Delay（可选）<input v-model="alphaForm.delay" type="number" min="0" step="1" /></label>
        <label>有效 Universe（可选）<input v-model="alphaForm.universe" :placeholder="selectedCase.universe||'继承任务范围'" /></label>
      </template>
      <label class="full">表达式 / Selection / Combo<textarea v-model="alphaForm.expression" rows="2" /></label>
      <label class="full">数据字段<textarea v-model="alphaForm.fields" rows="2" /></label>
      <label class="full">操作符及组合<textarea v-model="alphaForm.operators" rows="2" /></label>
      <label v-if="selectedCase?.ppa">PPA 操作符调用次数<input v-model="alphaForm.operatorCount" type="number" min="0" step="1" /></label>
      <label class="full">Idea<textarea v-model="alphaForm.idea" rows="2" /></label>
      <label class="full">Rationale for data used<textarea v-model="alphaForm.dataReason" rows="2" /></label>
      <label class="full">Rationale for operators used<textarea v-model="alphaForm.operatorReason" rows="2" /></label>
      <label class="full">经济含义、失效条件与不确定性<textarea v-model="alphaForm.economics" rows="2" /></label>
      <label class="full">固定回测设置与预回测证据<textarea v-model="alphaForm.settings" rows="2" /></label>
      <label class="full">Simulation 回执 / 恢复 ID / 分支引用<textarea v-model="alphaForm.receipt" rows="2" /></label>
      <label class="full">指标单位与口径<textarea v-model="alphaForm.units" rows="2" /></label>
      <div class="actions full"><button type="submit" class="primary" :disabled="!ready || busy || !selectedCase">保存手工 Alpha（审核待补）</button><button @click="closeEditor" type="button">取消</button></div>
    </form>
    <h3 class="subheading">研究任务（{{ casePage?.total ?? '未知' }}）</h3>
    <FilterBar v-model:query="caseSearch" :direction="caseDirection" :busy="caseLoading||busy" placeholder="任务 ID / 名称 / Dataset" sort-label="记录 ID" @search="searchCase" @order="orderCase" @refresh="refreshCases" />
    <div v-if="caseRows.length" class="cards">
      <article v-for="c in caseRows" :key="c.id" class="card">
        <h3>{{ c.name }}</h3><p>{{ c.workflow }} · {{ c.region || '区域待核对' }} · {{ c.phase }}</p>
        <p>{{ [c.dataset?'Dataset '+c.dataset:'',c.category?'Category '+c.category:'',c.delay!=null?'D'+c.delay:'',c.universe?'Universe '+c.universe:'',c.ppa?'PPA':''].filter(Boolean).join(' · ') || (c.workflow==='optimization'?'来源 Alpha '+(c.sourceId||'待补'):'范围待补') }}</p>
        <p>{{ c.objective || '研究目标待补' }}</p>
        <p>关联 Alpha：{{ c.alpha_count }}</p>
        <div class="actions"><button type="button" :disabled="busy||editorOpen||caseLoading" @click="openEditor('case',c)">查看与编辑研究任务</button></div>
      </article>
    </div>
    <p v-else-if="casePage" class="notice">当前查询没有匹配手工研究记录。</p>
    <PaginationControls :result="casePage" :page-size="caseSize" :busy="caseLoading||busy" @page="goCase" @size="resizeCase" />
    <h3 class="subheading">手工 Alpha（{{ alphaPage?.total ?? '未知' }}）</h3>
    <FilterBar v-model:query="alphaSearch" :direction="alphaDirection" :busy="alphaLoading||busy" placeholder="Alpha ID / 名称 / 任务" sort-label="记录 ID" @search="searchAlpha" @order="orderAlpha" @refresh="refreshAlphas" />
    <DataTable v-if="alphaRows.length" :columns="alphaColumns" :rows="alphaRows" row-key="id" layout-key="manual-alpha" label="手工 Alpha 记录">
      <template #cell-c0="{row: a}">{{ a.name }}</template>
      <template #cell-c1="{row: a}">{{ a.alphaId || '未绑定' }}</template>
      <template #cell-c2="{row: a}">{{ a.case_name || '不存在' }}</template>
      <template #cell-c3="{row: a}">{{ a.receipt_present ? '仅有手工引用' : '待补' }}</template>
      <template #cell-c4="{row: a}"><button type="button" :disabled="busy||editorOpen||alphaLoading" @click="openEditor('alpha',a)">编辑与审核证据</button></template>
    </DataTable>
    <PaginationControls :result="alphaPage" :page-size="alphaSize" :busy="alphaLoading||busy" @page="goAlpha" @size="resizeAlpha" />
  </StatePanel>
  <p class="notice">手工研究任务和 Alpha 的创建/编辑均为本地研究记录，不会启动 Agent 或 Simulation；所有硬约束、字段与审核信息按原记录契约保存。列表分页；打开编辑时读取完整原始快照及 ETag，冲突不自动覆盖。</p>
</template>
