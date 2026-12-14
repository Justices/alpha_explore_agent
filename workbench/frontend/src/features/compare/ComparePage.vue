<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { agentAlphaRows, manualAlphaRows, comparisonFields, getValue } from './compare.js'
const store=useWorkbenchStore(),route=useRoute()
const selection=ref([]),search=ref('')
const seeded=ref(false)
const requestedSelection=computed(()=>{
  const values=value=>Array.isArray(value)?value:value?[value]:[]
  return [...values(route.query.agent).map(id=>'agent:'+id),...values(route.query.manual).map(id=>'manual:'+id)]
})
const agent=computed(()=>agentAlphaRows(store.agent))
const manual=computed(()=>manualAlphaRows(store.records))
const all=computed(()=>[...agent.value.map(x=>({...x,key:'agent:'+x.id})),...manual.value.map(x=>({...x,key:'manual:'+x.id}))])
const selected=computed(()=>selection.value.map(key=>all.value.find(x=>x.key===key)).filter(Boolean))
const filtered=computed(()=>all.value.filter(x=>(x.key+' '+x.name).toLowerCase().includes(search.value.toLowerCase())))
watch(all,rows=>{
  selection.value=selection.value.filter(key=>rows.some(x=>x.key===key))
  if(!seeded.value&&rows.length){selection.value=requestedSelection.value.filter(key=>rows.some(x=>x.key===key)).slice(0,4);seeded.value=true}
},{immediate:true})
function toggle(row){
  if(selection.value.includes(row.key))selection.value=selection.value.filter(k=>k!==row.key)
  else if(selection.value.length<4)selection.value=[...selection.value,row.key]
}
</script>
<template>
  <StatePanel title="Alpha 指标并排对比（最多四条）" :error="''" :loading="false" :empty="false">
    <p v-if="store.errors.recordsResult" class="notice error">项目记录不可读：{{ store.errors.recordsResult }}</p>
    <p v-if="store.errors.agent" class="notice error">Agent 状态不可读：{{ store.errors.agent }}</p>
    <p class="notice">只有 Agent Candidate ID、Alpha ID、策略与证据 SHA 严格关联的唯一非模拟审核记录才提供 Agent 指标；手工 Alpha 非权威，不参与资格判断。</p>
    <p v-if="store.agent?.global_alpha_pool?.status!=='available'" class="notice warn-text">Agent 候选池不可读取，不能补造候选指标。</p>
    <label class="notice">搜索 Alpha <input v-model="search" type="search" placeholder="Alpha ID" /></label>
    <div class="compare-options">
      <label v-for="row in filtered" :key="row.key" class="check">
        <input type="checkbox" :checked="selection.includes(row.key)" :disabled="selection.length>=4&&!selection.includes(row.key)" @change="toggle(row)" />
        {{ row.source }} · {{ row.name }} · {{ row.evidenceAvailable?'审核证据已关联':'评估明细未核验/手工' }}
      </label>
      <p v-if="!filtered.length" class="notice">没有匹配记录。</p>
    </div>
    <p class="notice">已选择 {{ selected.length }}/4</p>
    <div v-if="selected.length" class="scroll"><table>
      <thead><tr><th>指标</th><th v-for="r in selected" :key="r.key">{{ r.name }}</th></tr></thead>
      <tbody><tr v-for="[field,label] in comparisonFields" :key="field">
        <th>{{ label }}</th><td v-for="r in selected" :key="r.key" class="wrap">{{ getValue(r,field) }}</td>
      </tr></tbody></table></div>
    <p v-else class="notice">请选择需要比较的 Alpha。</p>
  </StatePanel>
</template>
