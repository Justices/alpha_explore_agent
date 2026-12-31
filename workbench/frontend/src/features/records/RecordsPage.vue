<script setup>
import {exportDatabaseRecord} from '../../shared/api/database.js'
import { ElAlert, ElButton, ElCheckbox, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import DataTable from '../../shared/ui/DataTable.vue'
import { computed, onBeforeUnmount, reactive, ref, toRaw, watch } from 'vue'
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
import { confirmAction } from '../../shared/ui/confirm.js'
import './records.css'

const store=useWorkbenchStore()
const downloads=new AbortController()
onBeforeUnmount(()=>downloads.abort())
const cloneRecord=value=>JSON.parse(JSON.stringify(toRaw(value)))
const snapshot=ref(null)
const ready=computed(()=>!!snapshot.value?.records&&/^"[0-9a-f]{64}"$/.test(snapshot.value?.etag||''))
const cases=computed(()=>snapshot.value?.records?.cases||[])
const alphas=computed(()=>snapshot.value?.records?.alphas||[])
const caseQuery=usePagedQuery(args=>readRecordPage('cases',args),{key:'records-cases',initialDirection:'asc'})
const alphaQuery=usePagedQuery(args=>readRecordPage('alphas',args),{key:'records-alphas',initialDirection:'asc'})
const {result:casePage,items:caseRows,error:caseError,loading:caseLoading,query:caseSearch,direction:caseDirection,pageSize:caseSize,go:goCase,search:searchCase,order:orderCase,resize:resizeCase,refresh:refreshCases}=caseQuery
const {result:alphaPage,items:alphaRows,error:alphaError,loading:alphaLoading,query:alphaSearch,direction:alphaDirection,pageSize:alphaSize,go:goAlpha,search:searchAlpha,order:orderAlpha,resize:resizeAlpha,refresh:refreshAlphas}=alphaQuery
function refreshLists(){return Promise.all([refreshCases(),refreshAlphas()])}
watch(()=>store.refreshVersion,()=>{if(!caseLoading.value&&!alphaLoading.value)refreshLists()})
const revisionMismatch=computed(()=>casePage.value && alphaPage.value && casePage.value.revision!==alphaPage.value.revision)
const revision=computed(()=>revisionMismatch.value ? null : casePage.value?.revision ?? alphaPage.value?.revision)
const readOnly=computed(()=>casePage.value?.writable!==true || alphaPage.value?.writable!==true || revisionMismatch.value)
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
  if(readOnly.value||busy.value||editorOpen.value)return
  busy.value=true;error.value='';snapshot.value=null
  try{
    await loadSnapshot(revision.value)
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
  if(editorOpen.value){
    const ok=await confirmAction({
      title:'放弃未保存编辑？',
      message:'重新读取版本会丢弃当前未保存的编辑，确认继续？',
      tone:'warning',
      confirmText:'放弃并刷新'
    })
    if(!ok||busy.value)return
  }
  closeEditor();await refreshLists()
}
const caseForm=reactive({name:'',workflow:'regular',region:'',dataset:'',category:'',delay:'1',universe:'',
  sourceId:'',sourceType:'',sourceSnapshot:'',objective:'',constraints:'',ppa:false,
  scopeEvidence:'',coverage:'',budget:''})
const alphaForm=reactive({caseId:'',name:'',alphaId:'',dataset:'',category:'',delay:'',universe:'',
  expression:'',fields:'',operators:'',operatorCount:'',idea:'',dataReason:'',operatorReason:'',
  economics:'',settings:'',receipt:'',units:''})
const selectedCase=computed(()=>cases.value.find(row=>row.id===alphaForm.caseId)||null)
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
    snapshot.value={...snapshot.value,records:next,etag}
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
  if(!revision.value||busy.value||editorOpen.value)return
  busy.value=true;error.value=''
  try{
    await exportDatabaseRecord('manual',revision.value,downloads.signal)
  }catch(e){error.value=e.message}
  finally{snapshot.value=null;busy.value=false}
}
async function importRecords(event){
  const file=event.target.files?.[0]
  event.target.value=''
  if(!file || readOnly.value || busy.value || editorOpen.value)return
  try {
    if(file.size>5*1024*1024)throw new Error('文件超过 5 MB')
    busy.value=true;error.value=''
    await loadSnapshot()
    const incoming=assertEnvelope(JSON.parse(await file.text()))
    const merged=mergeRecords(snapshot.value.records,incoming)
    const ok=await confirmAction({
      title:'确认合并导入',
      message:'将导入的记录与本地项目状态合并。同 ID 冲突会拒绝覆盖，服务端将完整验证。',
      details:[
        {label:'导入文件名',value:file.name},
        {label:'合并后任务数',value:merged.cases?.length??0},
        {label:'合并后 Alpha 数',value:merged.alphas?.length??0}
      ],
      confirmText:'确认合并导入'
    })
    if(!ok)return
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
  <StatePanel title="手工研究记录" :error="''" :loading="false" :empty="false">
    <ElAlert v-if="caseError||alphaError" type="error" :closable="false" show-icon :title="caseError||alphaError" />
    <p v-if="caseLoading||alphaLoading" class="notice">正在读取项目记录页…</p>
    <p>手工记录保存在项目数据库，不会启动回测或授予 Alpha 资格。修改表达式、设置或指标后，需要重新核对相关审核证据。</p>
    <p v-if="revisionMismatch" class="warn-text" role="status">研究任务与 Alpha 列表版本不一致，请刷新列表版本后再操作。</p>
    <p v-else-if="casePage?.writable===false || alphaPage?.writable===false" role="status">当前工作台仅有读取和导出权限。</p>
    <div class="actions">
      <ElButton type="primary" :disabled="readOnly||busy||editorOpen" @click="openEditor('case')">新建手工任务</ElButton>
      <ElButton :disabled="readOnly||busy||editorOpen||!casePage?.case_count" @click="openEditor('alpha')">新建手工 Alpha</ElButton>
      <span v-if="editorOpen" role="status">编辑内容尚未保存，请保存或取消后导出</span>
      <ElButton :disabled="!revision||busy||editorOpen" @click="exportRecords">JSON 导出</ElButton>
      <ElButton :disabled="readOnly||busy||editorOpen" @click="upload?.click()">JSON 合并导入</ElButton>
      <input ref="upload" type="file" accept="application/json,.json" hidden @change="importRecords" />
      <ElButton :disabled="busy" @click="resetSnapshot">刷新列表版本</ElButton>
    </div>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <form v-if="mode==='case'" class="form-grid" @submit.prevent="addCase">
      <label>任务名称<ElInput v-model="caseForm.name" required maxlength="200" /></label>
      <SelectField label="工作流" v-model="caseForm.workflow">
        <ElOption value="regular" label="Regular / PPA" />
        <ElOption value="super" label="Super" />
        <ElOption value="optimization" label="指定 Alpha 优化" />
      </SelectField>
      <label>Region<ElInput v-model="caseForm.region" :required="caseForm.workflow!=='optimization'" placeholder="USA" /></label>
      <template v-if="caseForm.workflow==='regular'">
        <label>Dataset ID（可多个，逗号分隔）<ElInput v-model="caseForm.dataset" placeholder="analyst10, ..." /></label>
        <label>Category（可选）<ElInput v-model="caseForm.category" /></label>
        <label>Delay（Regular 固定为 1）<ElInput :model-value="1" readonly /></label>
        <label>Universe（可选）<ElInput v-model="caseForm.universe" /></label>
        <ElCheckbox v-model="caseForm.ppa">显式 PPA Profile</ElCheckbox>
      </template>
      <label v-if="caseForm.workflow==='super'">Super Delay（可选）<ElInput v-model.number="caseForm.delay" type="number" min="0" step="1" /></label>
      <template v-if="caseForm.workflow==='optimization'">
        <label>来源 Alpha ID<ElInput v-model="caseForm.sourceId" required /></label>
        <SelectField label="来源类型" v-model="caseForm.sourceType" empty-label="按来源快照核实">
          <ElOption value="regular" label="Regular" />
          <ElOption value="super" label="Super" />
        </SelectField>
        <label class="full">来源快照引用<ElInput type="textarea" resize="vertical" v-model="caseForm.sourceSnapshot" :rows="2" /></label>
      </template>
      <label class="full">研究目标<ElInput type="textarea" resize="vertical" v-model="caseForm.objective" :rows="2" /></label>
      <label class="full">额外硬约束（创建后锁定）<ElInput type="textarea" resize="vertical" v-model="caseForm.constraints" :rows="2" /></label>
      <label class="full">范围证据 / Dataset 选择理由<ElInput type="textarea" resize="vertical" v-model="caseForm.scopeEvidence" :rows="2" /></label>
      <label class="full">有效组合、已探索、未探索与未解决项<ElInput type="textarea" resize="vertical" v-model="caseForm.coverage" :rows="2" /></label>
      <label class="full">预算、已消耗与停止原因<ElInput type="textarea" resize="vertical" v-model="caseForm.budget" :rows="2" /></label>
      <div class="actions full"><ElButton native-type="submit" type="primary" :disabled="!ready || busy">保存手工任务</ElButton><ElButton @click="closeEditor">取消</ElButton></div>
    </form>
    <form v-if="mode==='alpha'" class="form-grid" @submit.prevent="addAlpha">
      <SelectField label="关联研究任务" v-model="alphaForm.caseId" aria-required="true"
        clearable value-on-clear="" placeholder="请选择任务" filterable>
        <ElOption v-for="c in cases" :key="c.id" :value="c.id" :label="c.name + ' / ' + c.workflow" />
      </SelectField>
      <label>Alpha 名称<ElInput v-model="alphaForm.name" required maxlength="200" /></label>
      <label>BRAIN Alpha ID（可选）<ElInput v-model="alphaForm.alphaId" /></label>
      <template v-if="selectedCase?.workflow==='regular'">
        <label>有效 Dataset（可选）<ElInput v-model="alphaForm.dataset" :placeholder="selectedCase.dataset||'继承任务范围'" /></label>
        <label>有效 Category（可选）<ElInput v-model="alphaForm.category" :placeholder="selectedCase.category||'继承任务范围'" /></label>
        <label>有效 Delay（可选）<ElInput v-model.number="alphaForm.delay" type="number" min="0" step="1" /></label>
        <label>有效 Universe（可选）<ElInput v-model="alphaForm.universe" :placeholder="selectedCase.universe||'继承任务范围'" /></label>
      </template>
      <label class="full">表达式 / Selection / Combo<ElInput type="textarea" resize="vertical" v-model="alphaForm.expression" :rows="2" /></label>
      <label class="full">数据字段<ElInput type="textarea" resize="vertical" v-model="alphaForm.fields" :rows="2" /></label>
      <label class="full">操作符及组合<ElInput type="textarea" resize="vertical" v-model="alphaForm.operators" :rows="2" /></label>
      <label v-if="selectedCase?.ppa">PPA 操作符调用次数<ElInput v-model.number="alphaForm.operatorCount" type="number" min="0" step="1" /></label>
      <label class="full">Idea<ElInput type="textarea" resize="vertical" v-model="alphaForm.idea" :rows="2" /></label>
      <label class="full">Rationale for data used<ElInput type="textarea" resize="vertical" v-model="alphaForm.dataReason" :rows="2" /></label>
      <label class="full">Rationale for operators used<ElInput type="textarea" resize="vertical" v-model="alphaForm.operatorReason" :rows="2" /></label>
      <label class="full">经济含义、失效条件与不确定性<ElInput type="textarea" resize="vertical" v-model="alphaForm.economics" :rows="2" /></label>
      <label class="full">固定回测设置与预回测证据<ElInput type="textarea" resize="vertical" v-model="alphaForm.settings" :rows="2" /></label>
      <label class="full">Simulation 回执 / 恢复 ID / 分支引用<ElInput type="textarea" resize="vertical" v-model="alphaForm.receipt" :rows="2" /></label>
      <label class="full">指标单位与口径<ElInput type="textarea" resize="vertical" v-model="alphaForm.units" :rows="2" /></label>
      <div class="actions full"><ElButton native-type="submit" type="primary" :disabled="!ready || busy || !selectedCase">保存手工 Alpha（审核待补）</ElButton><ElButton @click="closeEditor">取消</ElButton></div>
    </form>
    <h3 class="subheading" v-if="casePage">研究任务（{{ casePage?.total ?? '未知' }}）</h3>
    <FilterBar v-if="casePage?.case_count || caseSearch || caseRows.length" v-model:query="caseSearch" :direction="caseDirection" :busy="caseLoading||busy" placeholder="任务 ID / 名称 / Dataset" sort-label="记录 ID" @search="searchCase" @order="orderCase" @refresh="refreshCases" />
    <div v-if="caseRows.length" class="cards">
      <article v-for="c in caseRows" :key="c.id" class="card">
        <h3>{{ c.name }}</h3><p>{{ c.workflow }} · {{ c.region || '区域待核对' }} · {{ c.phase }}</p>
        <p>{{ [c.dataset?'Dataset '+c.dataset:'',c.category?'Category '+c.category:'',c.delay!=null?'D'+c.delay:'',c.universe?'Universe '+c.universe:'',c.ppa?'PPA':''].filter(Boolean).join(' · ') || (c.workflow==='optimization'?'来源 Alpha '+(c.sourceId||'待补'):'范围待补') }}</p>
        <p>{{ c.objective || '研究目标待补' }}</p>
        <p>关联 Alpha：{{ c.alpha_count }}</p>
        <div class="actions"><ElButton :disabled="readOnly||busy||editorOpen||caseLoading" @click="openEditor('case',c)">查看与编辑研究任务</ElButton></div>
      </article>
    </div>
    <p v-else-if="casePage" class="notice">当前查询没有匹配手工研究记录。</p>
    <PaginationControls :result="casePage" :page-size="caseSize" :busy="caseLoading||busy" @page="goCase" @size="resizeCase" />
    <h3 v-if="alphaPage?.alpha_count || alphaSearch || alphaRows.length" class="subheading">手工 Alpha（{{ alphaPage?.total ?? '未知' }}）</h3>
    <FilterBar v-if="alphaPage?.alpha_count || alphaSearch || alphaRows.length" v-model:query="alphaSearch" :direction="alphaDirection" :busy="alphaLoading||busy" placeholder="Alpha ID / 名称 / 任务" sort-label="记录 ID" @search="searchAlpha" @order="orderAlpha" @refresh="refreshAlphas" />
    <DataTable stack-on-mobile v-if="alphaRows.length" :columns="alphaColumns" :rows="alphaRows" row-key="id" layout-key="manual-alpha" label="手工 Alpha 记录">
      <template #cell-c0="{row: a}">{{ a.name }}</template>
      <template #cell-c1="{row: a}">{{ a.alphaId || '未绑定' }}</template>
      <template #cell-c2="{row: a}">{{ a.case_name || '不存在' }}</template>
      <template #cell-c3="{row: a}">{{ a.receipt_present ? '仅有手工引用' : '待补' }}</template>
      <template #cell-c4="{row: a}"><ElButton :disabled="readOnly||busy||editorOpen||alphaLoading" @click="openEditor('alpha',a)">编辑与审核证据</ElButton></template>
    </DataTable>
    <PaginationControls :result="alphaPage" :page-size="alphaSize" :busy="alphaLoading||busy" @page="goAlpha" @size="resizeAlpha" />
  </StatePanel>
</template>
