<script setup>
import {computed,onUnmounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {catalogSettings,catalogDatasetPage,categoryStructure,datasetStructure} from '../../shared/api/catalog.js'
import {refreshTaxonomy} from '../../shared/api/data-intelligence.js'
import {exactScope} from '../../shared/catalog/scope.js'
import ScopePicker from '../../shared/ui/ScopePicker.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'
import CognitionLaunchPanel from './CognitionLaunchPanel.vue'
import '../catalog/catalog.css'

const route=useRoute(),store=useWorkbenchStore()
const query=key=>typeof route.query[key]==='string'?route.query[key]:''
const scope=ref({region:query('region'),delay:query('delay'),universe:query('universe')})
const mode=ref(query('dataset')?'fields':'datasets')
const category=ref(query('category')),dataset=ref(query('dataset'))
const settings=ref(null),directory=ref(null),profile=ref(null),launch=ref(null)
const search=ref(''),pageSize=ref(20),error=ref(''),notice=ref(''),busy=ref(false),publishing=ref(false)
let generation=0,controller=null,disposed=false
const ready=computed(()=>exactScope(scope.value,settings.value?.scopes))
const verifiedTarget=computed(()=>{
  if(!ready.value||directory.value?.complete!==true)return null
  if(mode.value==='datasets'&&directory.value.categories.some(row=>row.id===category.value))
    return {category_id:category.value}
  if(mode.value==='fields'&&directory.value.datasets.some(row=>row.id===dataset.value))
    return {dataset_id:dataset.value}
  return null
})
const classification=computed(()=>profile.value?.research_classification)
const claims=computed(()=>profile.value?.semantic_profile?.claims||[])
const classifiedProfiles=computed(()=>profile.value?.classified_profiles)
const datasetProfile=computed(()=>classifiedProfiles.value?.dataset_profile)
const families=computed(()=>classifiedProfiles.value?.field_families||[])
const datasetMembers=computed(()=>classifiedProfiles.value?.dataset_members||[])
const canBuild=computed(()=>verifiedTarget.value&&profile.value&&profile.value.taxonomy_status!=='UNAVAILABLE'&&
  ['NOT_FOUND','PROPOSED','STALE'].includes(profile.value.taxonomy_status)&&
  (profile.value.taxonomy_status==='NOT_FOUND'||/^[0-9a-f]{64}$/.test(profile.value.taxonomy_sha256||'')))
function invalidate(){
  generation++;controller?.abort();busy.value=false;profile.value=null;launch.value=null;error.value='';notice.value=''
}
function scopeChanged(value){
  invalidate();scope.value=value;directory.value=null;category.value='';dataset.value='';search.value=''
}
function targetChanged(){
  invalidate();category.value='';dataset.value='';search.value=''
}
async function run(read,apply){
  if(disposed||publishing.value)return false
  const current=++generation;controller?.abort();controller=new AbortController();busy.value=true;error.value=''
  try{const result=await read(controller.signal);if(current!==generation)return false;apply(result);return true}
  catch(e){if(current===generation&&e.name!=='AbortError')error.value=e.message;return false}
  finally{if(current===generation)busy.value=false}
}
async function readSettings(){
  invalidate();settings.value=null;directory.value=null
  const ok=await run(signal=>catalogSettings({signal}),value=>settings.value=value)
  if(ok&&!ready.value){scope.value={region:'',delay:'',universe:''};category.value='';dataset.value=''}
  if(ok&&ready.value)await readDirectory()
}
async function readDirectory(page=1){
  if(!ready.value)return
  profile.value=null;launch.value=null;directory.value=null
  const selected={...scope.value}
  await run(signal=>catalogDatasetPage(selected,{signal,page,pageSize:pageSize.value,q:search.value.trim()}),value=>{
    directory.value=value
    if(!value.complete||!value.categories.some(row=>row.id===category.value))category.value=''
    if(!value.complete||!value.datasets.some(row=>row.id===dataset.value))dataset.value=''
  })
}
function selectDataset(id){invalidate();dataset.value=id}
function selectCategory(id){invalidate();category.value=id}
async function inspect(){
  const target=verifiedTarget.value
  if(!target)return
  profile.value=null;launch.value=null
  const selected={...scope.value}
  await run(async signal=>{
    if(target.dataset_id)return datasetStructure(selected,{datasetId:target.dataset_id,signal})
    const report=await categoryStructure(selected,{category:target.category_id,signal})
    const row=report.items.find(item=>item.id===target.category_id)
    if(!row)throw new Error('当前 Category 未返回可核对的分类证据')
    return row
  },value=>profile.value=value)
}
function openBuild(){
  if(!canBuild.value||busy.value||publishing.value)return
  launch.value={target:{...verifiedTarget.value},expected:profile.value.taxonomy_sha256||null}
}
async function updateRules(){
  if(!canBuild.value||busy.value||publishing.value||!profile.value.taxonomy_sha256)return
  if(!window.confirm('使用当前已发布规则增量分类？不调用模型或 Simulation。'))return
  const target={...verifiedTarget.value},expected=profile.value.taxonomy_sha256,selected={...scope.value}
  publishing.value=true;error.value='';notice.value=''
  try{
    const result=await refreshTaxonomy(selected,target,expected)
    notice.value='分类更新 '+result.status+' · 复用 '+(result.reused??'未知')+' · 重新分类 '+(result.classified??'未知')
    profile.value=null
  }catch(e){error.value=e.message;profile.value=null}
  finally{publishing.value=false}
}
function started(result){
  notice.value='认知任务已受理：'+result.task_id+'；请在研究任务核对执行状态，完成后重新读取知识。'
  launch.value=null;profile.value=null
}
watch(()=>store.credentials?.configured,enabled=>{
  if(!enabled){invalidate();settings.value=null;directory.value=null;category.value='';dataset.value=''}
})
onUnmounted(()=>{disposed=true;generation++;controller?.abort()})
</script>

<template>
  <StatePanel title="构建范围与目标" :empty="false">
    <p class="notice">本页负责语义归类与画像构建。先明确读取平台范围与目录，再选择认知目标并授权模型；不发起 Simulation，不提交 Alpha。原生 Category 与研究分类分别保留。</p>
    <p v-if="!store.credentials?.configured" class="notice">请先在系统管理配置账号。</p>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <p v-if="notice" class="notice" role="status">{{notice}}</p>
    <div class="actions"><button :disabled="busy||publishing||!!launch||!store.credentials?.configured" @click="readSettings">读取平台范围</button><RouterLink to="/tasks">认知任务</RouterLink><RouterLink to="/data-intelligence">浏览分类与关系</RouterLink></div>
    <ScopePicker :model-value="scope" :scopes="settings?.scopes||[]" :disabled="busy||publishing||!!launch||!settings" @update:model-value="scopeChanged"/>
    <div v-if="ready" class="actions">
      <label><input v-model="mode" type="radio" value="datasets" :disabled="busy||publishing||!!launch" @change="targetChanged"/> Dataset 归类（指定 Category）</label>
      <label><input v-model="mode" type="radio" value="fields" :disabled="busy||publishing||!!launch" @change="targetChanged"/> DataField 归类与语义画像（指定 Dataset）</label>
      <button :disabled="busy||publishing||!!launch" @click="readDirectory(1)">读取 Dataset 目录</button>
    </div>
    <p v-if="directory&&!directory.complete" class="notice warn-text">目录证据不完整，不允许启动认知。</p>
    <div v-if="directory?.complete&&mode==='datasets'" class="actions">
      <label>Category <select :value="category" :disabled="busy||publishing||!!launch" @change="selectCategory($event.target.value)"><option value="">请选择 Category</option><option v-for="row in directory.categories" :key="row.id" :value="row.id">{{row.name||row.id}}</option></select></label>
    </div>
    <div v-if="directory?.complete&&mode==='fields'">
      <form class="actions" @submit.prevent="readDirectory(1)"><label>搜索 Dataset<input v-model="search" maxlength="200" :disabled="busy||publishing||!!launch"/></label><button :disabled="busy||publishing||!!launch">查询</button></form>
      <p>当前 Dataset：{{dataset||'未选择'}}</p>
      <div class="scroll"><table><thead><tr><th>Dataset</th><th>操作</th></tr></thead><tbody><tr v-for="row in directory.items" :key="row.id"><td>{{row.id}} · {{row.name||'未知'}}</td><td><button :disabled="busy||publishing||!!launch" @click="selectDataset(row.id)">选择</button></td></tr></tbody></table></div>
      <PaginationControls :result="directory" :page-size="pageSize" :busy="busy||publishing||!!launch" @page="readDirectory" @size="pageSize=$event;readDirectory(1)"/>
    </div>
    <button :disabled="busy||publishing||!!launch||!verifiedTarget" @click="inspect">读取当前分类与画像状态</button>
  </StatePanel>
  <StatePanel v-if="profile" title="分类与语义证据" :empty="false">
    <p>分类状态 {{profile.taxonomy_status||'UNKNOWN'}} · 当前版本 {{profile.taxonomy_sha256||'未发布'}}</p>
    <p v-if="classification">扫描 {{classification.scanned_count}} · 已归类 {{classification.classified_count}} · 未归类 {{classification.unclassified_ids?.length??'未知'}} · 冲突 {{classification.conflicts?.length??'未知'}}</p>
    <p v-else>没有当前有效分类；不能将未知视为已建成。</p>
    <div v-if="classification?.groups?.length" class="scroll"><table><thead><tr><th>分类轴</th><th>标签</th><th>成员数</th></tr></thead><tbody><tr v-for="group in classification.groups" :key="group.axis+':'+group.label"><td>{{group.axis}}</td><td>{{group.label}}</td><td>{{group.count}}</td></tr></tbody></table></div>
    <div v-if="datasetProfile" class="notice">字段族 {{datasetProfile.family_count}} · 已进入字段族 {{datasetProfile.family_member_count}} / {{datasetProfile.coverage.total}} · 未进入字段族 {{datasetProfile.without_family_count}} · 实测 {{datasetProfile.observations_status}}<div class="muted">Dataset 画像版本 {{datasetProfile.version}}</div></div>
    <details v-if="families.length"><summary>字段族画像（{{families.length}}）</summary><div v-for="family in families" :key="family.family_id" class="notice"><strong>{{family.label}}</strong> · 成员 {{family.member_count}} · 支持语义样本 {{family.semantic_support_count}} · 冲突 {{family.conflicting_member_ids.length}} · 实测 {{family.observations_status}}<div v-for="(claim,index) in family.semantic_claims" :key="index">{{claim.axis}} · {{claim.statement}}（代表样本：{{claim.support_member_ids.join('、')}}；{{claim.limitations}}）</div><div class="muted">族版本 {{family.version}}</div></div></details>
    <p v-if="datasetMembers.length">逐 Dataset 分类索引 {{datasetMembers.length}}；独立 Dataset 语义画像尚待补齐。</p>
    <p v-if="claims.length">当前分区语义主张（模型推断，非实测）：</p>
    <div v-for="(claim,index) in claims" :key="index" class="notice"><strong>{{claim.axis}}</strong> · {{claim.statement}}<div class="muted">{{claim.limitations}}</div></div>
    <p class="notice">分类规则对完整分区执行，但模型发现及逐字段语义单次最多覆盖 100 个样本；尚无全量语义覆盖或字段族实测统计聚合证明。六维诊断由字段预研单独负责。</p>
    <div class="actions"><button class="primary" :disabled="!canBuild||busy||publishing||!!launch" @click="openBuild">构建分类与语义画像</button><button :disabled="!canBuild||!profile.taxonomy_sha256||busy||publishing||!!launch" @click="updateRules">使用现有规则增量归类</button></div>
  </StatePanel>
  <CognitionLaunchPanel v-if="launch" :scope="scope" :target="launch.target" workflow="data_cognition" :expected="launch.expected" :default-field-semantics="true" @started="started" @cancel="launch=null"/>
</template>
