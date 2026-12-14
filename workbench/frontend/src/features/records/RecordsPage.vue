<script setup>
import { computed, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { saveRecords } from '../../shared/api/records.js'
import { assertEnvelope, mergeRecords, createManualCase, createManualAlpha, updateManualCase, caseSourceChanged, invalidateAlphaEvidence } from './records.js'
import RecordAlphaEditor from './RecordAlphaEditor.vue'
import RecordCaseEditor from './RecordCaseEditor.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './records.css'

const store=useWorkbenchStore()
const ready=computed(()=>!!store.recordsResult?.records && !!store.recordsResult?.etag && !store.errors.recordsResult)
const cases=computed(()=>store.records?.cases||[])
const alphas=computed(()=>store.records?.alphas||[])
const busy=ref(false),error=ref(''),notice=ref(''),upload=ref(null)
const mode=ref('')
const editingAlpha=ref(null)
const editingCase=ref(null)
const caseForm=reactive({name:'',workflow:'regular',region:'',sourceId:'',objective:'',ppa:false})
const alphaForm=reactive({caseId:'',name:'',alphaId:'',expression:'',idea:'',economics:''})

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
    Object.assign(caseForm,{name:'',workflow:'regular',region:'',sourceId:'',objective:'',ppa:false})
  } catch(e) { if(!error.value) error.value=e.message }
}
async function addAlpha(){
  try {
    await persist({...store.records,alphas:[...alphas.value,createManualAlpha(alphaForm,cases.value)]})
    mode.value=''
    Object.assign(alphaForm,{caseId:'',name:'',alphaId:'',expression:'',idea:'',economics:''})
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
        ?invalidateAlphaEvidence(alpha,{...structuredClone(alpha),metrics:{...(alpha.metrics||{})}},true)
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
    <p class="notice">手工记录不是 Agent 的实测审核证据。此处管理 v1 JSON、新建记录及手工 Alpha 编辑。修改表达式、设置、指标和上游审核证据时，复用原有依赖链失效规则；后端仍负责最终 schema 校验与 ETag 冲突控制。</p>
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
      <label>任务名称<input v-model="caseForm.name" required /></label>
      <label>工作流
        <select v-model="caseForm.workflow">
          <option value="regular">Regular / PPA</option><option value="super">Super</option><option value="optimization">指定 Alpha 优化</option>
        </select>
      </label>
      <label>Region<input v-model="caseForm.region" :required="caseForm.workflow!=='optimization'" placeholder="USA" /></label>
      <label v-if="caseForm.workflow==='optimization'">来源 Alpha ID<input v-model="caseForm.sourceId" required /></label>
      <label v-if="caseForm.workflow==='regular'" class="check"><input v-model="caseForm.ppa" type="checkbox" />PPA Profile</label>
      <label class="full">研究目标<textarea v-model="caseForm.objective" /></label>
      <div class="actions"><button type="submit" class="primary" :disabled="!ready || busy">保存手工任务</button><button @click="mode=''" type="button">取消</button></div>
    </form>
    <form v-if="mode==='alpha'" class="form-grid" @submit.prevent="addAlpha">
      <label>关联研究任务
        <select v-model="alphaForm.caseId" required>
          <option value="">请选择任务</option><option v-for="c in cases" :key="c.id" :value="c.id">{{ c.name }} / {{ c.workflow }}</option>
        </select>
      </label>
      <label>Alpha 名称<input v-model="alphaForm.name" required /></label>
      <label>BRAIN Alpha ID（可选）<input v-model="alphaForm.alphaId" /></label>
      <label class="full">表达式 / Selection / Combo<textarea v-model="alphaForm.expression" /></label>
      <label class="full">Idea<textarea v-model="alphaForm.idea" /></label>
      <label class="full">经济含义<textarea v-model="alphaForm.economics" /></label>
      <div class="actions"><button type="submit" class="primary" :disabled="!ready || busy">保存手工 Alpha（审核待补）</button><button @click="mode=''" type="button">取消</button></div>
    </form>
    <h3 class="subheading">研究任务（{{ cases.length }}）</h3>
    <div v-if="cases.length" class="cards">
      <article v-for="c in cases" :key="c.id" class="card">
        <h3>{{ c.name }}</h3><p>{{ c.workflow }} · {{ c.region || '区域待核对' }} · {{ c.phase }}</p>
        <p>{{ c.objective || '研究目标待补' }}</p>
        <p>关联 Alpha：{{ alphas.filter(a=>a.caseId===c.id).length }}</p>
        <div class="actions"><button type="button" :disabled="!ready || busy" @click="editingCase=structuredClone(c)">查看与编辑研究任务</button></div>
      </article>
    </div>
    <p v-else class="notice">当前项目没有手工研究记录。</p>
    <h3 class="subheading">手工 Alpha（{{ alphas.length }}）</h3>
    <div v-if="alphas.length" class="scroll"><table><thead><tr><th>名称</th><th>Alpha ID</th><th>关联任务</th><th>回测证据</th><th>操作</th></tr></thead>
      <tbody><tr v-for="a in alphas" :key="a.id">
        <td>{{ a.name }}</td><td>{{ a.alphaId || '未绑定' }}</td>
        <td>{{ cases.find(c=>c.id===a.caseId)?.name || '不存在' }}</td>
        <td>{{ a.receipt ? '仅有手工引用' : '待补' }}</td><td><button type="button" :disabled="!ready || busy || !cases.find(c=>c.id===a.caseId)" @click="editingAlpha=structuredClone(a)">编辑与审核证据</button></td>
      </tr></tbody></table></div>
  </StatePanel>
  <p class="notice">手工 Alpha 编辑现已迁移，并复用原证据失效依赖链；研究任务编辑与分类知识图谱完整交互仍使用 <a href="/">旧版工作台</a>。迁移通过回归前不移除旧功能。</p>
</template>
