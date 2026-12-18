<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
import { listModels, platformSettings, issuePlan, issueLaunch } from '../../shared/api/research.js'
import { catalogDatasetPage } from '../../shared/api/catalog.js'
import { prepareFieldCatalog, prepareOperatorCatalog } from '../../shared/api/catalog.js'
import { makeResearchRequest, isResearchRequestReady } from './requests.js'

const store = useWorkbenchStore()
const form = reactive({
  workflow:'regular', region:'', universe:'', category:'', delay:'',
  alpha_id:'', objective:'', lead:'', executor:'',
  ppa:false, continuous:true, max_batches:'', max_simulations:'',
  simulation_slots:'1', max_iterations:'1'
})
const settings = ref(null), models = ref([]), catalog = ref(null), categoryOptions=ref([])
const selected = ref([]), search = ref(''), busy = ref(false), optionsLoading = ref(false), catalogLoading = ref(false)
const datasetPage = ref(1), datasetPageSize = ref(20), selectedDatasetMetadata = new Map()
let datasetSearchTimer = null, bulkGeneration = 0, bulkAbort = null
const bulkBusy = ref(false)
const error = ref(''), catalogError = ref(''), result = ref(null), requiresReview = ref(false)
const fieldPreparationBusy = ref(false), operatorPreparationBusy = ref(false)
const directoryNotice = ref(''), directoryError = ref('')
let catalogGeneration = 0, catalogAbort=null
const operation = {fingerprint:'', id:''}
const scopes = computed(() => settings.value?.scopes || [])
const regions = computed(() => [...new Set(scopes.value.filter(s => form.workflow !== 'regular' || s.delay === 1).map(s => s.region))].sort())
const universes = computed(() => [...new Set(scopes.value.filter(s => s.region === form.region && s.delay === 1).flatMap(s => s.universes || []))].sort())
const delays = computed(() => [...new Set(scopes.value.filter(s => s.region === form.region).map(s => s.delay))].sort((a,b)=>a-b))
const datasets = computed(() => catalog.value?.items || [])
const shownDatasets = computed(() => datasets.value)
const scopeReady = computed(() => form.workflow === 'optimization'
  ? (!form.region || regions.value.includes(form.region))
  : !!form.region && regions.value.includes(form.region))
const ready = computed(() => !busy.value && !bulkBusy.value && !requiresReview.value &&
  store.credentials?.configured === true && !optionsLoading.value &&
  scopeReady.value && (form.workflow !== 'regular' || (catalog.value?.complete === true && datasets.value.length > 0 && !catalogLoading.value)))
const planReady = computed(() => ready.value && isResearchRequestReady(form, selected.value, 'plan'))
const researchReady = computed(() => ready.value && models.value.length > 0 && isResearchRequestReady(form, selected.value, 'research'))
const catalogStatus = computed(() => !catalog.value ? '目录尚未读取' : catalog.value.complete
  ? '有效目录 · ' + (catalog.value.cache_status || '来源未标记')
  : '目录不完整：' + (catalog.value.missing_universes || []).join('、'))
const launchHint = computed(() => {
  if (!store.credentials?.configured || busy.value || requiresReview.value) return ''
  if (optionsLoading.value) return '正在读取可选范围和模型…'
  if (!scopeReady.value) return '请选择研究地区。'
  if (form.workflow === 'regular' && !ready.value) return '请先确认数据集目录完整且有匹配项。'
  try { makeResearchRequest(form,selected.value,'research'); return '' }
  catch (e) { return e.message }
})

async function refreshOptions(force = false) {
  if (!store.credentials?.configured) return
  optionsLoading.value = true
  if (force) store.refreshLaunchState()
  const res = await Promise.allSettled([platformSettings(force), listModels()])
  if (res[0].status === 'fulfilled') settings.value = res[0].value
  else { settings.value = null; error.value = res[0].reason.message }
  if (res[1].status === 'fulfilled') models.value = res[1].value
  else { models.value = []; error.value = '模型注册中心不可用：' + res[1].reason.message }
  optionsLoading.value = false
}
function cancelDatasetBulk(){bulkGeneration++;bulkAbort?.abort();bulkBusy.value=false}
async function loadDatasets({ refresh = false, page = 1, resetSelection = false } = {}) {
  cancelDatasetBulk()
  const generation = ++catalogGeneration
  catalogAbort?.abort();catalogAbort=new AbortController()
  clearTimeout(datasetSearchTimer)
  if(resetSelection){catalog.value=null;selected.value=[];selectedDatasetMetadata.clear();search.value=''}
  catalogError.value = ''
  if (form.workflow !== 'regular' || !form.region || !store.credentials?.configured) {
    catalog.value = null
    catalogLoading.value=false
    if (resetSelection) { selected.value = []; selectedDatasetMetadata.clear() }
    return
  }
  catalogLoading.value = true
  try {
    const result = await catalogDatasetPage(
      {region:form.region,delay:1,universe:form.universe},
      {category:form.category,refresh,page,pageSize:datasetPageSize.value,q:search.value,direction:'asc',signal:catalogAbort.signal}
    )
    if (generation === catalogGeneration) {
      catalog.value = result
      if(!form.category)categoryOptions.value=result.categories
      datasetPage.value = result.page
      for (const row of result.items || []) selectedDatasetMetadata.set(row.id,row)
      selected.value = selected.value.filter(id => result.datasets.some(row => row.id === id))
    }
  } catch (e) {
    if (generation === catalogGeneration&&e.name!=='AbortError') { catalogError.value = e.message; catalog.value = null;selected.value=[];selectedDatasetMetadata.clear() }
  } finally {
    if (generation === catalogGeneration) catalogLoading.value = false
  }
}
watch(() => [form.workflow,form.region,form.universe,form.category], (next,previous) => {
  if(next.slice(0,3).some((value,i)=>value!==previous[i]))categoryOptions.value=[]
  datasetPage.value=1
  loadDatasets({page:1,resetSelection:true})
})
watch(search, () => {
  cancelDatasetBulk()
  clearTimeout(datasetSearchTimer)
  datasetSearchTimer=setTimeout(()=>loadDatasets({page:1}),250)
})
watch(() => store.credentials?.configured, v => { if (v) { refreshOptions(); loadDatasets() } else {catalogGeneration++;catalogAbort?.abort();cancelDatasetBulk();catalog.value=null;categoryOptions.value=[];selected.value=[];selectedDatasetMetadata.clear();catalogLoading.value=false} })
function changeWorkflow() {
  form.region = ''; form.universe = ''; form.category = ''; form.delay = ''; form.alpha_id = ''
  error.value = ''; result.value = null
}
function changeRegion() { form.universe=''; form.category=''; form.delay='' }
function changeUniverse() { form.category='' }
function toggleDataset(id) {
  if(catalogLoading.value||bulkBusy.value||catalog.value?.complete!==true||!shownDatasets.value.some(row=>row.id===id))return
  selected.value = selected.value.includes(id) ? selected.value.filter(x=>x!==id) : [...selected.value,id]
}
function refreshDatasetCatalog() {
  if (catalogLoading.value || !form.region || !store.credentials?.configured) return
  loadDatasets({refresh:true,page:1})
}
function changeDatasetPage(page) {
  if (catalogLoading.value || !Number.isInteger(page) || page<1 || page>(catalog.value?.total_pages||1)) return
  loadDatasets({page})
}
function changeDatasetPageSize(size) {
  if (catalogLoading.value) return
  datasetPageSize.value=size
  changeDatasetPage(1)
}
function selectAllShownDatasets() {
  selected.value = mergeSelection(selected.value,shownDatasets.value.map(row=>row.id))
}
function clearDatasetSelection() { selected.value = [] }
function deselectDatasetPage(){selected.value=removeSelectionKeys(selected.value,shownDatasets.value.map(row=>row.id))}
async function selectAllMatchingDatasets(){
  if(bulkBusy.value||catalogLoading.value||catalog.value?.complete!==true)return
  const gen=++bulkGeneration
  bulkAbort?.abort();bulkAbort=new AbortController()
  const scope={region:form.region,delay:1,universe:form.universe},category=form.category,q=search.value
  bulkBusy.value=true;catalogError.value=''
  try{
    const rows=new Map();let total=null,totalPages=null
    for(let page=1;totalPages===null||page<=totalPages;page++){
      const result=await catalogDatasetPage(scope,{category,q,page,pageSize:100,direction:'asc',signal:bulkAbort.signal})
      if(gen!==bulkGeneration)return
      if(!result.complete||result.page!==page||(total!==null&&total!==result.total))throw new Error('Dataset 目录分页发生变化，请重新读取后全选')
      total=result.total;totalPages=result.total_pages
      for(const row of result.items){if(rows.has(row.id))throw new Error('Dataset 分页存在重复记录');rows.set(row.id,row)}
    }
    if(rows.size!==total)throw new Error('Dataset 搜索结果未完整读取')
    if(gen!==bulkGeneration)return
    for(const [id,row] of rows)selectedDatasetMetadata.set(id,row)
    selected.value=mergeSelection(selected.value,[...rows.keys()])
  }catch(e){if(gen===bulkGeneration&&e.name!=='AbortError')catalogError.value=e.message}
  finally{if(gen===bulkGeneration)bulkBusy.value=false}
}
async function prepareSelectedFieldCatalog() {
  if (fieldPreparationBusy.value || operatorPreparationBusy.value || !selected.value.length || catalog.value?.complete !== true) return
  const selectedIds=[...selected.value],region=form.region
  const allowedUniverses=new Set(form.universe?[form.universe]:universes.value)
  const groups = new Map()
  for (const row of selectedIds.map(id=>selectedDatasetMetadata.get(id)).filter(Boolean)) {
    const targets = (form.universe ? [form.universe] : (row.universes || [])).filter(value=>allowedUniverses.has(value))
    for (const universe of targets) {
      if (!groups.has(universe)) groups.set(universe,new Set())
      groups.get(universe).add(row.id)
    }
  }
  if (!groups.size) { directoryError.value = '所选 Dataset 没有可核验的有效 Universe 归属，不能准备字段目录'; return }
  if (!window.confirm('按平台返回的 Dataset / Universe 归属准备字段目录？仅读取元数据，不调用模型、不发起 Simulation。')) return
  fieldPreparationBusy.value = true; directoryError.value = ''; directoryNotice.value = ''
  try {
    for (const [universe,ids] of groups) await prepareFieldCatalog({region,delay:1,universe},[...ids])
    directoryNotice.value = '字段目录准备请求已完成：'+groups.size+' 个 Universe 分区、'+selectedIds.length+' 个所选 Dataset。请在目录页面重新读取字段分区。'
  } catch (e) { directoryError.value = e.message }
  finally { fieldPreparationBusy.value = false }
}
async function prepareOperatorDirectory() {
  if (operatorPreparationBusy.value || fieldPreparationBusy.value || !store.credentials?.configured) return
  if (!window.confirm('准备并缓存 BRAIN 算子目录？仅读取平台元数据，不调用模型、不发起 Simulation。')) return
  operatorPreparationBusy.value = true; directoryError.value = ''; directoryNotice.value = ''
  try {
    const result = await prepareOperatorCatalog()
    directoryNotice.value = '算子目录准备请求已完成：'+(result.status || '服务端已返回')+'。'
  } catch (e) { directoryError.value = e.message }
  finally { operatorPreparationBusy.value = false }
}
function newOperation(kind,payload) {
  const fingerprint = kind + JSON.stringify(payload)
  if (operation.fingerprint !== fingerprint) {
    operation.fingerprint = fingerprint
    operation.id = crypto.randomUUID().replaceAll('-','')
  }
  return {...payload, operation_id:operation.id}
}
async function submit(kind) {
  if (kind === 'plan' ? !planReady.value : !researchReady.value) return
  error.value = ''
  let payload
  try { payload = makeResearchRequest(form, selected.value, kind) }
  catch (e) { error.value = e.message; return }
  if (kind === 'plan') {
    if (!window.confirm('范围预检会读取平台目录并保存研究证据，但不会发起 Simulation。确认执行？')) return
  } else if (!window.confirm('即将启动真实 BRAIN 研究，可能调用模型并发起 Simulation，但绝不会自动提交 Alpha。请确认所选硬约束、模型和预算。')) return
  busy.value = true
  try {
    const request = newOperation(kind, payload)
    result.value = kind === 'plan' ? await issuePlan(request) : await issueLaunch(request)
    requiresReview.value = true
    await store.refresh()
  } catch(e) {
    error.value = e.message
    if (e.status === undefined || e.status >= 500) requiresReview.value = true
  } finally { busy.value = false }
}
async function reconcile() {
  await store.refresh()
  result.value = null
  requiresReview.value = false
  error.value = '已刷新本地记录；请人工核对上一次请求是否成功。再次发起完全相同的请求仍复用相同 operation_id。'
}
const preview = computed(() => {
  try { return JSON.stringify(makeResearchRequest(form, selected.value, 'plan'),null,2) }
  catch(e) { return e.message }
})
onMounted(() => { refreshOptions(); loadDatasets() })
onUnmounted(() => {clearTimeout(datasetSearchTimer);cancelDatasetBulk();catalogGeneration++;catalogAbort?.abort()})
</script>

<template>
  <StatePanel title="选择研究范围">
    <template #actions>
      <button type="button" :disabled="busy || optionsLoading || !store.credentials?.configured" @click="refreshOptions(true)">刷新平台范围</button>
    </template>
    <p v-if="store.errors.credentials" class="notice error">{{ store.errors.credentials }}</p>
    <div v-if="!store.credentials?.configured" class="notice warn-text">
      BRAIN 凭证未配置；不可发起平台研究。
      <RouterLink to="/system">前往系统管理配置凭证</RouterLink>
    </div>
    <div class="form-grid">
      <label>研究类型
        <select v-model="form.workflow" @change="changeWorkflow">
          <option value="regular">Regular / PPA</option>
          <option value="super">Super Alpha</option>
          <option value="optimization">指定 Alpha 优化</option>
        </select>
      </label>
      <label>地区 Region{{ form.workflow === 'optimization' ? '（可留空，以来源为准）' : '（必选）' }}
        <select v-model="form.region" :disabled="optionsLoading || !store.credentials?.configured" @change="changeRegion">
          <option value="">{{ form.workflow === 'optimization' ? '从来源 Alpha 自动确定' : '请选择实际平台 Region' }}</option>
          <option v-for="region in regions" :key="region" :value="region">{{ region }}</option>
        </select>
      </label>
      <template v-if="form.workflow==='regular'">
        <label>延迟天数 Delay<input value="1" readonly /></label>
        <label>股票池 Universe（可选）
          <select v-model="form.universe" :disabled="!form.region" @change="changeUniverse">
            <option value="">探索全部有效 Universe</option>
            <option v-for="u in universes" :key="u" :value="u">{{ u }}</option>
          </select>
        </label>
        <label>分类 Category（可选）
          <select aria-label="Category" v-model="form.category" :disabled="!categoryOptions.length||catalogLoading">
            <option value="">探索所有 Category</option>
            <option v-for="c in categoryOptions" :key="c.id" :value="c.id">{{ c.name || c.id }}</option>
          </select>
        </label>
        <div class="full">
          <p v-if="!form.region" class="muted">先选择地区，再按需限定股票池、分类和数据集。留空的可选项将探索全部有效范围。</p>
          <template v-else>
            <strong>Dataset（可多选，不选则按有效范围自动探索）</strong>
            <p class="notice">{{ catalogLoading ? '目录读取中…' : catalogStatus }}</p>
            <p v-if="catalogError" class="notice error">{{ catalogError }}</p>
            <template v-if="catalog">
              <input v-model="search" type="search" placeholder="搜索 Dataset ID 或名称" :disabled="!catalog" />
              <div class="dataset-list">
                <label v-for="row in shownDatasets" :key="row.id" class="check">
                  <input type="checkbox" :checked="selected.includes(row.id)" :disabled="catalogLoading||bulkBusy" @change="toggleDataset(row.id)" />
                  {{ row.id }} · {{ row.name || '名称未提供' }}
                </label>
                <p v-if="!catalogLoading && catalog.complete && !shownDatasets.length" class="notice">没有匹配的数据集，请调整搜索或分类。</p>
              </div>
              <PaginationControls :result="catalog" :page-size="datasetPageSize" :busy="catalogLoading||bulkBusy" :sizes="[20,50,100]" @page="changeDatasetPage" @size="changeDatasetPageSize" />
              <p class="muted">已选择 {{ selected.length }} 个 Dataset（跨页保留选择）</p>
              <BulkSelection :keys="shownDatasets.map(row=>row.id)" :selected="selected" :busy="catalogLoading||bulkBusy||fieldPreparationBusy||!catalog?.complete" all-results @select-page="selectAllShownDatasets" @select-all="selectAllMatchingDatasets" @deselect-page="deselectDatasetPage" @clear="clearDatasetSelection"/>
            </template>
            <p v-if="bulkBusy" class="notice" role="status">正在读取全部匹配 Dataset…</p>
            <div class="actions">
              <button type="button" :disabled="catalogLoading || !store.credentials?.configured" @click="refreshDatasetCatalog">刷新 Dataset 目录</button>
            </div>
          </template>
          <details class="catalog-tools">
            <summary>提前准备目录（可选）</summary>
            <p>研究时会按需读取字段与算子。提前准备只读取平台元数据。</p>
            <div class="actions">
            <button type="button" :disabled="!selected.length || bulkBusy || !catalog?.complete || fieldPreparationBusy || operatorPreparationBusy" @click="prepareSelectedFieldCatalog">{{ fieldPreparationBusy ? '准备字段目录中…' : '预先准备所选 Dataset 字段目录' }}</button>
            <button type="button" :disabled="operatorPreparationBusy || fieldPreparationBusy || !store.credentials?.configured" @click="prepareOperatorDirectory">{{ operatorPreparationBusy ? '准备算子目录中…' : '预先准备算子目录' }}</button>
            </div>
          </details>
          <p v-if="directoryNotice" class="notice" role="status">{{ directoryNotice }}</p>
          <p v-if="directoryError" class="notice error" role="alert">{{ directoryError }}</p>
        </div>
      </template>
      <template v-if="form.workflow==='super'">
        <label>Super Delay（可选）
          <select v-model="form.delay" :disabled="!form.region">
            <option value="">使用配置范围</option>
            <option v-for="d in delays" :key="d" :value="String(d)">{{ d }}</option>
          </select>
        </label>
      </template>
      <label v-if="form.workflow==='optimization'">来源 Alpha ID<input v-model="form.alpha_id" placeholder="YPaepL9o" /></label>
      <h3 class="full">研究目标与预算</h3>
      <template v-if="form.workflow==='regular'">
        <label>回测槽位（1–8）<input v-model="form.simulation_slots" type="number" min="1" max="8" step="1" /></label>
        <label>每 Dataset 批次预算（可选）<input v-model="form.max_batches" type="number" min="1" step="1" placeholder="沿用配置" /></label>
        <label>回测总预算（可选）<input v-model="form.max_simulations" type="number" min="1" step="1" placeholder="沿用配置" /></label>
        <div class="actions">
          <label class="check"><input v-model="form.continuous" type="checkbox" /> 自动持续研究</label>
          <label class="check"><input v-model="form.ppa" type="checkbox" /> PPA Profile</label>
        </div>
      </template>
      <label v-if="form.workflow!=='regular'">最大研究轮次（1–20）<input v-model="form.max_iterations" type="number" min="1" max="20" /></label>
      <label class="full">{{ form.workflow==='optimization' ? '优化目标' : '研究目标' }}
        <textarea v-model="form.objective" rows="3" />
      </label>
      <label>研究规划 Lead
        <select v-model="form.lead" :disabled="!models.length">
          <option value="">请选择模型 / Agent</option>
          <option v-for="m in models" :key="m.id" :value="m.id">{{ m.id }} · {{ m.kind }} / {{ m.provider }}</option>
        </select>
      </label>
      <label>研究执行 Executor
        <select v-model="form.executor" :disabled="!models.length">
          <option value="">请选择模型 / Agent</option>
          <option v-for="m in models" :key="m.id" :value="m.id">{{ m.id }} · {{ m.kind }} / {{ m.provider }}</option>
        </select>
      </label>
    </div>
    <div class="actions launch-actions">
      <span class="muted">可用槽位 {{ store.errors.slots?'未知':store.slots?.available??'未知' }}</span>
      <button type="button" :disabled="!planReady" @click="submit('plan')">范围预检（无 Simulation）</button>
      <button type="button" class="primary" :disabled="!researchReady" @click="submit('research')">{{ busy ? '创建中…' : '启动研究（可能真实回测）' }}</button>
    </div>
    <p v-if="launchHint && (form.region || form.workflow==='optimization')" role="status">{{launchHint}}</p>
    <p v-if="store.errors.slots" class="warn-text">{{store.errors.slots}}</p>
    <p v-if="result?.task_id"><RouterLink :to="{name:'task-detail',params:{taskId:result.task_id}}">查看本次任务</RouterLink></p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="requiresReview" class="notice warn-text">上次操作已发起或状态未知。先核对受管任务、启动历史和平台回执，切勿盲目重复提交。
      <button type="button" :disabled="store.loading" @click="reconcile">刷新本地状态并核对</button>
    </p>
    <details><summary>请求范围预览</summary><pre class="detail">{{ preview }}</pre></details>
    <details v-if="result"><summary>服务端操作回执</summary><pre class="detail">{{ JSON.stringify(result,null,2) }}</pre></details>
  </StatePanel>
</template>
