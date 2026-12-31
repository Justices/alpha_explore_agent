<script setup>
import { ElAlert, ElButton, ElCheckbox, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import {computed,ref,watch,onUnmounted} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
import {bestMetricKeys,comparisonFields,getValue} from './compare.js'
import {resultRows} from './result-rows.js'
import {readAlphaPage} from '../../shared/api/alpha-results.js'
import {readSimulationPage} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
const store=useWorkbenchStore(),route=useRoute(),router=useRouter()
const values=value=>Array.isArray(value)?value.filter(v=>typeof v==='string'&&v):typeof value==='string'&&value?[value]:[]
const selection=ref([...new Set([...values(route.query.agent).map(id=>'agent:'+id),...values(route.query.manual).map(id=>'manual:'+id),...values(route.query.simulation).map(id=>'simulation:'+id)])].slice(0,4))
const source=ref(route.query.simulation?'simulation':'agent'),search=ref('')
const readResults=(kind,args)=>kind==='simulation'?readSimulationPage({...args,verifiedOnly:true}):readAlphaPage(kind,args)
const picking=ref(!selection.value.length)
const browser=usePagedQuery(args=>readResults(source.value,args),{initialDirection:'asc',initialLoad:picking.value})
const coreFields=new Set(['source','region','simulationStatus','status','preferred','metrics.sharpe','metrics.fitness','metrics.turnover','metrics.drawdown','metrics.prod','metrics.self'])
const expanded=ref(route.query.expanded==='1')
const visibleFields=computed(()=>expanded.value ? comparisonFields : comparisonFields.filter(([field])=>
  coreFields.has(field) && (field!=='simulationStatus'||selected.value.some(row=>row.readbackAvailable))))
const bestByField=computed(()=>Object.fromEntries(visibleFields.value.map(([field])=>[field,bestMetricKeys(selected.value,field)])))
function syncQuery(){
  const query={}
  const agent=selection.value.filter(k=>k.startsWith('agent:')).map(k=>k.slice(6))
  const manual=selection.value.filter(k=>k.startsWith('manual:')).map(k=>k.slice(7))
  const simulation=selection.value.filter(k=>k.startsWith('simulation:')).map(k=>k.slice(11))
  if(agent.length)query.agent=agent
  if(manual.length)query.manual=manual
  if(simulation.length)query.simulation=simulation
  if(expanded.value)query.expanded='1'
  router.replace({name:'compare',query}).catch(()=>{})
}
const {result,items,error,loading,query,pageSize,go,search:applySearch,resize}=browser
const filtered=computed(()=>resultRows(source.value,items.value))
const selected=ref([]),selectionError=ref(''),selectionLoading=ref(false),missing=ref([])
let generation=0,controller=null,timer=null
async function loadSelected(){
  const id=++generation
  controller?.abort();controller=new AbortController()
  selected.value=[];missing.value=[];selectionError.value='';selectionLoading.value=true
  const keys=[...selection.value]
  try{
    const pages=await Promise.all(['agent','manual','simulation'].map(async kind=>{
      const ids=keys.filter(key=>key.startsWith(kind+':')).map(key=>key.slice(kind.length+1))
      if(!ids.length)return []
      const page=await readResults(kind,{ids,signal:controller.signal})
      if(kind==='agent'&&page.pool.status!=='available')throw new Error('Agent 候选池不可读取')
      return resultRows(kind,page.items)
    }))
    if(id!==generation)return
    const rows=pages.flat()
    selected.value=keys.map(key=>rows.find(row=>row.key===key)).filter(Boolean)
    missing.value=keys.filter(key=>!rows.some(row=>row.key===key))
  }catch(e){if(id===generation&&e.name!=='AbortError')selectionError.value=e.message}
  finally{if(id===generation)selectionLoading.value=false}
}
watch(selection,keys=>{if(!keys.length)picking.value=true;loadSelected();syncQuery()},{immediate:true})
watch(expanded,syncQuery)
watch(picking,open=>{
  if(open) {
    if(query.value===search.value)browser.refresh()
    else {query.value=search.value;applySearch()}
  } else {clearTimeout(timer);browser.invalidate()}
})
function selectionName(key) {
  const id=key.slice(key.indexOf(':')+1)
  return selected.value.find(row=>row.key===key)?.name || (key.startsWith('simulation:')?'回测 '+id.slice(0,8):id)
}
watch(source,()=>{browser.invalidate();go(1)},{flush:'sync'})
watch(search,value=>{clearTimeout(timer);timer=setTimeout(()=>{query.value=value;applySearch()},200)})
watch(()=>store.refreshVersion,()=>{if(picking.value&&!loading.value)browser.refresh();loadSelected()})
onUnmounted(()=>{generation++;controller?.abort();clearTimeout(timer)})
function toggle(row){
  if(selection.value.includes(row.key))selection.value=selection.value.filter(k=>k!==row.key)
  else if(selection.value.length<4)selection.value=[...selection.value,row.key]
}
</script>
<template>
  <StatePanel title="Alpha 指标并排对比（最多四条）" :empty="false">
    <template #actions>
      <ElButton v-if="selection.length" :aria-expanded="picking" @click="picking=!picking">{{picking?'收起选择列表':'添加或更换 Alpha'}}</ElButton>
    </template>
    <p>审核指标仅来自已匹配的审核记录。回测指标与手工记录不代表资格通过。</p>
    <template v-if="picking">
    <div class="actions">
      <SelectField label="来源" v-model="source">
        <ElOption value="agent" label="Agent" />
        <ElOption value="simulation" label="已核验本地回执" />
        <ElOption value="manual" label="手工记录" />
      </SelectField>
      <label>搜索 Alpha<ElInput v-model="search" type="search" clearable maxlength="200" placeholder="Alpha ID" /></label>
      <ElButton @click="browser.refresh();loadSelected()">重新读取</ElButton>
    </div>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="source==='agent'&&result?.pool?.status==='unavailable'" class="notice warn-text">Agent 候选池不可读取，不能补造候选指标。</p>
    <BulkSelection :keys="filtered.map(row=>row.key)" :selected="selection" :limit="4" :busy="loading" @select-page="selection=mergeSelection(selection,filtered.map(row=>row.key),4)||selection" @deselect-page="selection=removeSelectionKeys(selection,filtered.map(row=>row.key))" @clear="selection=[]"/>
    <div class="compare-options">
      <ElCheckbox v-for="row in filtered" :key="row.key" :model-value="selection.includes(row.key)" :disabled="selection.length>=4&&!selection.includes(row.key)" @change="toggle(row)">{{row.source}} · {{row.name}} · {{row.readbackAvailable?'本地回执已核验（非审核）':row.evidenceAvailable?'审核证据已关联':'评估明细未核验/手工'}}</ElCheckbox>
      <p v-if="loading" class="notice">读取成果页…</p>
      <p v-else-if="result&&!filtered.length" class="notice">没有匹配记录。</p>
    </div>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize" />
    </template>
    <div v-if="selection.length" class="actions"><ElButton v-for="key in selection" :key="key" @click="selection=selection.filter(value=>value!==key)" :title="key">移除 {{selectionName(key)}}</ElButton></div>
    <ElAlert v-if="selectionError" type="error" :closable="false" show-icon :title="selectionError" />
    <p v-if="missing.length" class="notice warn-text">当前不存在的记录：{{missing.join('、')}}</p>
    <p v-if="selectionLoading" class="notice">重新核对所选证据…</p>
    <div class="actions">
      <span>已选择 {{selection.length}}/4</span>
      <ElButton v-if="selected.length" :aria-expanded="expanded" @click="expanded=!expanded">{{expanded?'只看核心指标':'展开全部指标和证据'}}</ElButton>
    </div>
    <div v-if="selected.length" class="scroll compare-scroll"><table class="compare-table">
      <thead><tr><th>指标</th><th v-for="r in selected" :key="r.key">{{r.name}}</th></tr></thead>
      <tbody><tr v-for="[field,label] in visibleFields" :key="field">
        <th>{{label}}</th>
        <td v-for="r in selected" :key="r.key" class="wrap" :class="{'metric-best':bestByField[field]?.has(r.key),'metric-num':field.startsWith('metrics.')}">
          {{getValue(r,field)}}
        </td>
      </tr></tbody></table></div>
    <p v-else-if="!selectionLoading" class="notice">请选择需要比较的 Alpha。</p>
  </StatePanel>
</template>
<style scoped>
.compare-options{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:8px;margin:12px 17px;max-height:250px;overflow:auto}
.compare-options .el-checkbox{margin:0;padding:6px 10px;border:1px solid var(--line);border-radius:8px}
.compare-options .el-checkbox.is-checked{border-color:var(--el-color-primary-light-5);background:var(--el-color-primary-light-9)}
.compare-scroll{max-height:70vh}
.compare-table thead th{position:sticky;top:0;z-index:2}
.compare-table tbody th{position:sticky;left:0;z-index:1;background:var(--bg-surface-alt);color:var(--text-regular);font-weight:500;min-width:140px}
.compare-table thead th:first-child{position:sticky;left:0;z-index:3}
.compare-table td.metric-num{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
.compare-table td.metric-best{background:var(--color-primary-soft);color:var(--text-accent-bright);font-weight:650}
</style>
