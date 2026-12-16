<script setup>
import {computed,ref,watch,onUnmounted} from 'vue'
import {useRoute} from 'vue-router'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import BulkSelection from '../../shared/ui/BulkSelection.vue'
import {mergeSelection,removeSelectionKeys} from '../../shared/ui/bulk-selection.js'
import {comparisonFields,getValue} from './compare.js'
import {resultRows} from './result-rows.js'
import {readAlphaPage} from '../../shared/api/alpha-results.js'
import {readSimulationPage} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
const store=useWorkbenchStore(),route=useRoute()
const values=value=>Array.isArray(value)?value.filter(v=>typeof v==='string'&&v):typeof value==='string'&&value?[value]:[]
const selection=ref([...new Set([...values(route.query.agent).map(id=>'agent:'+id),...values(route.query.manual).map(id=>'manual:'+id),...values(route.query.simulation).map(id=>'simulation:'+id)])].slice(0,4))
const source=ref(route.query.simulation?'simulation':'agent'),search=ref('')
const readResults=(kind,args)=>kind==='simulation'?readSimulationPage({...args,verifiedOnly:true}):readAlphaPage(kind,args)
const browser=usePagedQuery(args=>readResults(source.value,args),{initialDirection:'asc'})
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
watch(selection,loadSelected,{immediate:true})
watch(source,()=>{browser.invalidate();go(1)},{flush:'sync'})
watch(search,value=>{clearTimeout(timer);timer=setTimeout(()=>{query.value=value;applySearch()},200)})
watch(()=>store.refreshVersion,()=>{if(!loading.value){browser.refresh();loadSelected()}})
onUnmounted(()=>{generation++;controller?.abort();clearTimeout(timer)})
function toggle(row){
  if(selection.value.includes(row.key))selection.value=selection.value.filter(k=>k!==row.key)
  else if(selection.value.length<4)selection.value=[...selection.value,row.key]
}
</script>
<template>
  <StatePanel title="Alpha 指标并排对比（最多四条）" :empty="false">
    <p class="notice">只有 Agent Candidate ID、Alpha ID、策略与证据 SHA 严格关联的唯一非模拟审核记录才提供 Agent 指标；本地已核验回执仅展示本次回测指标，不代表审核或资格通过；手工 Alpha 非权威，不参与资格判断。按所选 ID 重新读取当前证据，不依赖浏览页。</p>
    <div class="actions">
      <label>来源<select v-model="source"><option value="agent">Agent</option><option value="simulation">已核验本地回执</option><option value="manual">手工记录</option></select></label>
      <label>搜索 Alpha<input v-model="search" type="search" maxlength="200" placeholder="Alpha ID" /></label>
      <button type="button" @click="browser.refresh();loadSelected()">重新读取</button>
    </div>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <p v-if="source==='agent'&&result?.pool?.status==='unavailable'" class="notice warn-text">Agent 候选池不可读取，不能补造候选指标。</p>
    <BulkSelection :keys="filtered.map(row=>row.key)" :selected="selection" :limit="4" :busy="loading" @select-page="selection=mergeSelection(selection,filtered.map(row=>row.key),4)||selection" @deselect-page="selection=removeSelectionKeys(selection,filtered.map(row=>row.key))" @clear="selection=[]"/>
    <div class="compare-options">
      <label v-for="row in filtered" :key="row.key" class="check">
        <input type="checkbox" :checked="selection.includes(row.key)" :disabled="selection.length>=4&&!selection.includes(row.key)" @change="toggle(row)" />
        {{row.source}} · {{row.name}} · {{row.readbackAvailable?'本地回执已核验（非审核）':row.evidenceAvailable?'审核证据已关联':'评估明细未核验/手工'}}
      </label>
      <p v-if="loading" class="notice">读取成果页…</p>
      <p v-else-if="result&&!filtered.length" class="notice">没有匹配记录。</p>
    </div>
    <PaginationControls :result="result" :page-size="pageSize" :busy="loading" @page="go" @size="resize" />
    <div v-if="selection.length" class="actions"><button v-for="key in selection" :key="key" type="button" @click="selection=selection.filter(value=>value!==key)">移除 {{key}}</button></div>
    <p v-if="selectionError" class="notice error" role="alert">{{selectionError}}</p>
    <p v-if="missing.length" class="notice warn-text">当前不存在的记录：{{missing.join('、')}}</p>
    <p v-if="selectionLoading" class="notice">重新核对所选证据…</p>
    <p class="notice">已选择 {{selected.length}}/4</p>
    <div v-if="selected.length" class="scroll"><table>
      <thead><tr><th>指标</th><th v-for="r in selected" :key="r.key">{{r.name}}</th></tr></thead>
      <tbody><tr v-for="[field,label] in comparisonFields" :key="field">
        <th>{{label}}</th><td v-for="r in selected" :key="r.key" class="wrap">{{getValue(r,field)}}</td>
      </tr></tbody></table></div>
    <p v-else-if="!selectionLoading" class="notice">请选择需要比较的 Alpha。</p>
  </StatePanel>
</template>
