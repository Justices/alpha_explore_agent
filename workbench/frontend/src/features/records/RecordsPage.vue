<script setup>
import { computed, reactive, ref, toRaw, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { saveRecords } from '../../shared/api/records.js'
import { assertEnvelope, mergeRecords, createManualCase, createManualAlpha, updateManualCase, caseSourceChanged, invalidateAlphaEvidence } from './records.js'
import RecordAlphaEditor from './RecordAlphaEditor.vue'
import RecordCaseEditor from './RecordCaseEditor.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './records.css'

const store=useWorkbenchStore()
const cloneRecord=value=>JSON.parse(JSON.stringify(toRaw(value)))
const ready=computed(()=>!!store.recordsResult?.records && !!store.recordsResult?.etag && !store.errors.recordsResult)
const cases=computed(()=>store.records?.cases||[])
const alphas=computed(()=>store.records?.alphas||[])
const busy=ref(false),error=ref(''),notice=ref(''),upload=ref(null)
const mode=ref('')
const editingAlpha=ref(null)
const editingCase=ref(null)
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
    const {body,etag}=await saveRecords(next,store.recordsResult.etag)
    store.recordsResult={records:next,etag}
    notice.value='服务端原子保存成功 · 研究任务 '+body.case_count+' · Alpha '+body.alpha_count
  } catch(e) {
    // Unknown save outcome or CAS conflict: do not reuse the stale revision.
    store.recordsResult=null
    error.value=e.message+'。记录版本已失效；请刷新后重新核对、重新编辑或重新导入。'
    throw e
  } finally { busy.value=false }
}
async function addCase(){
  try {
    await persist({...store.records,cases:[...cases.value,createManualCase(caseForm)]})
    mode.value=''
    Object.assign(caseForm,{name:'',workflow:'regular',region:'',dataset:'',category:'',delay:'1',universe:'',sourceId:'',sourceType:'',sourceSnapshot:'',objective:'',constraints:'',ppa:false,scopeEvidence:'',coverage:'',budget:''})
  } catch(e) { if(!error.value) error.value=e.message }
}
async function addAlpha(){
  try {
    await persist({...store.records,alphas:[...alphas.value,createManualAlpha(alphaForm,cases.value)]})
    mode.value=''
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
    await persist({...store.records,
      cases:cases.value.map(row=>row.id===nextCase.id?nextCase:row),
      alphas:nextAlphas})
    editingCase.value=null
  }catch(e){if(!error.value)error.value=e.message}
}

async function updateAlpha(next){
  try {
    await persist({...store.records,alphas:alphas.value.map(row=>row.id===next.id?next:row)})
    editingAlpha.value=null
  } catch(e) { if(!error.value) error.value=e.message }
}
function exportRecords(){
  if(!ready.value)return
  const blob=new Blob([JSON.stringify(store.records,null,2)],{type:'application/json'})
  const url=URL.createObjectURL(blob)
  const a=document.createElement('a')
  a.href=url;a.download='alpha-research-workbench-v1.json';a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
async function importRecords(event){
  const file=event.target.files?.[0]
  event.target.value=''
  if(!file || !ready.value || busy.value)return
  try {
    if(file.size>5*1024*1024)throw new Error('文件超过 5 MB')
    const incoming=assertEnvelope(JSON.parse(await file.text()))
    const merged=mergeRecords(store.records,incoming)
    if(!window.confirm('将导入的记录与本地项目状态合并。同 ID 冲突会拒绝覆盖，服务端将完整验证。确认继续？'))return
    await persist(merged)
  } catch(e) { if(!error.value)error.value='导入失败：'+e.message }
}
</script>
<template>
  <RecordCaseEditor v-if="editingCase" :case-record="editingCase" @save="updateCase" @cancel="editingCase=null" />
  <RecordAlphaEditor v-if="editingAlpha" :alpha="editingAlpha" :case-record="cases.find(c=>c.id===editingAlpha.caseId)" @save="updateAlpha" @cancel="editingAlpha=null" />
  <StatePanel title="手工研究记录 · 项目状态存储" :error="''" :loading="false" :empty="false">
    <p v-if="store.errors.recordsResult" class="notice error">{{ store.errors.recordsResult }}</p>
    <p v-if="store.loading && !store.recordsResult" class="notice">正在读取项目记录…</p>
    <p class="notice">手工记录不是 Agent 的实测审核证据。此处管理 v1 JSON、完整手工研究任务/Alpha 记录及审核证据。修改表达式、设置、指标和上游审核证据时，复用原有依赖链失效规则；后端仍负责最终 schema 校验与 ETag 冲突控制。</p>
    <div class="actions records-actions">
      <button type="button" :disabled="!ready || busy" @click="mode=mode==='case'?'':'case'">新建手工任务</button>
      <button type="button" :disabled="!ready || busy || !cases.length" @click="mode=mode==='alpha'?'':'alpha'">新建手工 Alpha</button>
      <button type="button" :disabled="!ready" @click="exportRecords">JSON 导出</button>
      <button type="button" :disabled="!ready || busy" @click="upload?.click()">JSON 合并导入</button>
      <input ref="upload" type="file" accept="application/json,.json" hidden @change="importRecords" />
      <button type="button" :disabled="store.loading || busy" @click="store.refresh()">重新读取 ETag</button>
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
      <div class="actions full"><button type="submit" class="primary" :disabled="!ready || busy">保存手工任务</button><button @click="mode=''" type="button">取消</button></div>
    </form>
    <form v-if="mode==='alpha'" class="form-grid" @submit.prevent="addAlpha">
      <label>关联研究任务
        <select v-model="alphaForm.caseId" required>
          <option value="">请选择任务</option><option v-for="c in cases" :key="c.id" :value="c.id">{{ c.name }} / {{ c.workflow }}</option>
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
      <div class="actions full"><button type="submit" class="primary" :disabled="!ready || busy || !selectedCase">保存手工 Alpha（审核待补）</button><button @click="mode=''" type="button">取消</button></div>
    </form>
    <h3 class="subheading">研究任务（{{ cases.length }}）</h3>
    <div v-if="cases.length" class="cards">
      <article v-for="c in cases" :key="c.id" class="card">
        <h3>{{ c.name }}</h3><p>{{ c.workflow }} · {{ c.region || '区域待核对' }} · {{ c.phase }}</p>
        <p>{{ [c.dataset?'Dataset '+c.dataset:'',c.category?'Category '+c.category:'',c.delay!=null?'D'+c.delay:'',c.universe?'Universe '+c.universe:'',c.ppa?'PPA':''].filter(Boolean).join(' · ') || (c.workflow==='optimization'?'来源 Alpha '+(c.sourceId||'待补'):'范围待补') }}</p>
        <p>{{ c.objective || '研究目标待补' }}</p>
        <p>关联 Alpha：{{ alphas.filter(a=>a.caseId===c.id).length }}</p>
        <div class="actions"><button type="button" :disabled="!ready || busy" @click="editingCase=cloneRecord(c)">查看与编辑研究任务</button></div>
      </article>
    </div>
    <p v-else class="notice">当前项目没有手工研究记录。</p>
    <h3 class="subheading">手工 Alpha（{{ alphas.length }}）</h3>
    <div v-if="alphas.length" class="scroll"><table><thead><tr><th>名称</th><th>Alpha ID</th><th>关联任务</th><th>回测证据</th><th>操作</th></tr></thead>
      <tbody><tr v-for="a in alphas" :key="a.id">
        <td>{{ a.name }}</td><td>{{ a.alphaId || '未绑定' }}</td>
        <td>{{ cases.find(c=>c.id===a.caseId)?.name || '不存在' }}</td>
        <td>{{ a.receipt ? '仅有手工引用' : '待补' }}</td><td><button type="button" :disabled="!ready || busy || !cases.find(c=>c.id===a.caseId)" @click="editingAlpha=cloneRecord(a)">编辑与审核证据</button></td>
      </tr></tbody></table></div>
  </StatePanel>
  <p class="notice">手工研究任务和 Alpha 的创建/编辑均为本地研究记录，不会启动 Agent 或 Simulation；所有硬约束、字段与审核信息按原记录契约保存。旧版保留用于尚未完成的全量浏览器兼容验收。</p>
</template>
