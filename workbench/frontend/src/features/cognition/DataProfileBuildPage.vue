<script setup>
import {computed,onUnmounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {catalogSettings,catalogDatasetPage,categoryStructure,datasetStructure,fieldMemberPage} from '../../shared/api/catalog.js'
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
const mode=ref(query('dataset')?'fields':query('target')==='scope'?'scope':'datasets')
const category=ref(query('category')),dataset=ref(query('dataset'))
const selectedDatasets=ref([]),selectedFields=ref([])
const explicitFields=ref('')
const settings=ref(null),directory=ref(null),profile=ref(null),launch=ref(null)
const members=ref(null),memberSearch=ref(''),memberFamily=ref(''),memberSize=ref(25)
const search=ref(''),pageSize=ref(20),error=ref(''),notice=ref(''),busy=ref(false),publishing=ref(false)
let generation=0,controller=null,disposed=false
const ready=computed(()=>exactScope(scope.value,settings.value?.scopes))
const verifiedTarget=computed(()=>{
  if(!ready.value||directory.value?.complete!==true)return null
  if(mode.value==='scope'&&/^[0-9a-f]{64}$/.test(directory.value.snapshot_sha256||''))
    return {kind:'scope'}
  if(mode.value==='multi'&&selectedDatasets.value.length&&selectedDatasets.value.every(id=>directory.value.datasets.some(r=>r.id===id)))
    return {kind:'datasets',dataset_ids:[...selectedDatasets.value].sort()}
  if(mode.value==='explicit'&&explicitFields.value.trim()){
    const groups=new Map()
    for(const line of explicitFields.value.trim().split(/\r?\n/)){
      const [dataset_id,...ids]=line.trim().split(/[\s,，]+/)
      if(!directory.value.datasets.some(r=>r.id===dataset_id)||!ids.length||ids.some(i=>!/^[\w-]+$/.test(i)))return null
      const all=[...(groups.get(dataset_id)||[]),...ids]
      if(new Set(all).size!==all.length)return null
      groups.set(dataset_id,all)
    }
    return {kind:'fields',fields:[...groups].map(([dataset_id,field_ids])=>({dataset_id,field_ids}))}
  }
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
const canBuild=computed(()=>verifiedTarget.value&&profile.value&&!!directory.value?.snapshot_sha256)
function invalidate(){
  selectedFields.value=[]
  generation++;controller?.abort();busy.value=false;profile.value=null;launch.value=null;members.value=null;memberFamily.value='';memberSearch.value='';error.value='';notice.value=''
}
function scopeChanged(value){
  explicitFields.value=''
  selectedDatasets.value=[]
  invalidate();scope.value=value;directory.value=null;category.value='';dataset.value='';search.value=''
}
function targetChanged(){
  selectedDatasets.value=[]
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
  profile.value=null;launch.value=null;members.value=null;memberFamily.value='';directory.value=null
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
  if(target.kind){
    launch.value={target,expected:null}
    return
  }
  profile.value=null;launch.value=null;members.value=null
  const selected={...scope.value}
  await run(async signal=>{
    if(target.dataset_id)return datasetStructure(selected,{datasetId:target.dataset_id,signal})
    const report=await categoryStructure(selected,{category:target.category_id,signal})
    const row=report.items.find(item=>item.id===target.category_id)
    if(!row)throw new Error('当前 Category 未返回可核对的分类证据')
    return row
  },value=>profile.value=value)
  if(profile.value&&target.dataset_id)await loadMembers(1)
}
async function loadMembers(page=1){
  const target=verifiedTarget.value
  if(!target?.dataset_id||!profile.value)return
  const family=classifiedProfiles.value?.field_families?.find(row=>row.family_id===memberFamily.value)
  const version=page>1?members.value?.version||'':''
  members.value=null
  await run(signal=>fieldMemberPage({...scope.value},{datasetId:target.dataset_id,page,
    pageSize:memberSize.value,q:memberSearch.value.trim(),axis:family?.axis||'',
    label:family?.label||'',version,signal}),value=>members.value=value)
}
function openBuild(){
  if(!canBuild.value||busy.value||publishing.value)return
  const target=verifiedTarget.value.category_id?{kind:'category',category_id:category.value}:{kind:'datasets',dataset_ids:[dataset.value]}
  launch.value={target,expected:profile.value.taxonomy_sha256||null}
}
function buildMembers(family){
  if(!verifiedTarget.value?.dataset_id||busy.value||launch.value)return
  const target=family?{kind:'family',dataset_id:dataset.value,family_id:memberFamily.value,taxonomy_sha256:profile.value.taxonomy_sha256}
    :{kind:'fields',fields:[{dataset_id:dataset.value,field_ids:[...selectedFields.value].sort()}]}
  launch.value={target,expected:profile.value.taxonomy_sha256||null}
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
      <label><input v-model="mode" type="radio" value="scope" :disabled="busy||publishing||!!launch" @change="targetChanged"/> Dataset 归类（全范围）</label>
      <label><input v-model="mode" type="radio" value="multi" :disabled="busy||publishing||!!launch" @change="targetChanged"/> 多 Dataset 画像</label>
      <label><input v-model="mode" type="radio" value="explicit" :disabled="busy||publishing||!!launch" @change="targetChanged"/> 按字段清单</label>
      <label><input v-model="mode" type="radio" value="datasets" :disabled="busy||publishing||!!launch" @change="targetChanged"/> Dataset 归类（指定 Category）</label>
      <label><input v-model="mode" type="radio" value="fields" :disabled="busy||publishing||!!launch" @change="targetChanged"/> DataField 归类与语义画像（指定 Dataset）</label>
      <button :disabled="busy||publishing||!!launch" @click="readDirectory(1)">读取 Dataset 目录</button>
    </div>
    <p v-if="directory&&!directory.complete" class="notice warn-text">目录证据不完整，不允许启动认知。</p>
    <div v-if="directory?.complete&&mode==='explicit'" class="notice">
      <label>每行先填写 Dataset ID，再填写字段 ID，使用空格或逗号分隔
        <textarea v-model="explicitFields" rows="5" :disabled="busy||!!launch"/>
      </label>
      <p v-if="explicitFields.trim()&&!verifiedTarget" class="warn-text">请核对 Dataset 归属、字段格式和重复项。</p>
    </div>
    <div v-if="directory?.complete&&mode==='scope'" class="notice">
      <p>全范围共 {{directory.datasets.length}} 个 Dataset，含 {{directory.uncategorized_count??'未知'}} 个平台未归属成员。分类规则将应用到完整目录。</p>
      <p v-if="!verifiedTarget" role="alert">未取得完整目录版本，请重新读取 Dataset 目录。</p>
      <p v-else>目录版本 <span class="mono">{{directory.snapshot_sha256}}</span></p>
    </div>
    <div v-if="directory?.complete&&mode==='datasets'" class="actions">
      <label>Category <select :value="category" :disabled="busy||publishing||!!launch" @change="selectCategory($event.target.value)"><option value="">请选择 Category</option><option v-for="row in directory.categories" :key="row.id" :value="row.id">{{row.name||row.id}}</option></select></label>
    </div>
    <div v-if="directory?.complete&&(mode==='fields'||mode==='multi')">
      <form class="actions" @submit.prevent="readDirectory(1)"><label>搜索 Dataset<input v-model="search" maxlength="200" :disabled="busy||publishing||!!launch"/></label><button :disabled="busy||publishing||!!launch">查询</button></form>
      <p v-if="mode==='multi'">已选 {{selectedDatasets.length}} 个 Dataset · {{selectedDatasets.join('、')}}</p>
      <p v-else>当前 Dataset {{dataset||'未选择'}}</p>
      <div class="scroll"><table><thead><tr><th>Dataset</th><th>操作</th></tr></thead><tbody><tr v-for="row in directory.items" :key="row.id"><td>{{row.id}} · {{row.name||'未知'}}</td><td>
        <label v-if="mode==='multi'"><input type="checkbox" :value="row.id" v-model="selectedDatasets" :disabled="busy||!!launch"/> 选择 {{row.id}}</label>
        <button v-else :disabled="busy||publishing||!!launch" @click="selectDataset(row.id)">选择</button>
      </td></tr></tbody></table></div>
      <PaginationControls :result="directory" :page-size="pageSize" :busy="busy||publishing||!!launch" @page="readDirectory" @size="pageSize=$event;readDirectory(1)"/>
    </div>
    <button :disabled="busy||publishing||!!launch||!verifiedTarget" @click="inspect">{{mode==='scope'?'制定全范围分类计划':mode==='multi'?'制定所选 Dataset 计划':mode==='explicit'?'制定字段计划':'读取当前分类与画像状态'}}</button>
  </StatePanel>
  <StatePanel v-if="profile" title="分类与语义证据" :empty="false">
    <p>分类状态 {{profile.taxonomy_status||'UNKNOWN'}} · 当前版本 {{profile.taxonomy_sha256||'未发布'}}</p>
    <p v-if="classification">扫描 {{classification.scanned_count}} · 已归类 {{classification.classified_count}} · 未归类 {{classification.unclassified_ids?.length??'未知'}} · 冲突 {{classification.conflicts?.length??'未知'}}</p>
    <p v-else>没有当前有效分类；不能将未知视为已建成。</p>
    <div v-if="classification?.groups?.length" class="scroll"><table><thead><tr><th>分类轴</th><th>标签</th><th>成员数</th></tr></thead><tbody><tr v-for="group in classification.groups" :key="group.axis+':'+group.label"><td>{{group.axis}}</td><td>{{group.label}}</td><td>{{group.count}}</td></tr></tbody></table></div>
    <div v-if="datasetProfile" class="notice">字段族 {{datasetProfile.family_count}} · 已进入字段族 {{datasetProfile.family_member_count}} / {{datasetProfile.coverage.total}} · 未进入字段族 {{datasetProfile.without_family_count}} · 实测 {{datasetProfile.observations_status}}<div class="muted">Dataset 画像版本 {{datasetProfile.version}}</div></div>
    <details v-if="families.length"><summary>字段族画像（{{families.length}}）</summary><div v-for="family in families" :key="family.family_id" class="notice"><strong>{{family.label}}</strong> · 成员 {{family.member_count}} · 支持语义样本 {{family.semantic_support_count}} · 冲突 {{family.conflicting_member_ids.length}} · 实测 {{family.observations_status}}<div v-for="(claim,index) in family.semantic_claims" :key="index">{{claim.axis}} · {{claim.statement}}（代表样本：{{claim.support_member_ids.join('、')}}；{{claim.limitations}}）</div><div class="muted">族版本 {{family.version}}</div></div></details>
    <p v-if="datasetMembers.length">逐 Dataset 分类索引 {{datasetMembers.length}}。独立语义可在数据集画像中核对。</p>
    <p v-if="claims.length">当前分区语义主张（模型推断，非实测）：</p>
    <div v-for="(claim,index) in claims" :key="index" class="notice"><strong>{{claim.axis}}</strong> · {{claim.statement}}<div class="muted">{{claim.limitations}}</div></div>
    <p class="notice">字段语义按模型调用预算分批补全。请在任务结果中核对剩余字段、缺少描述和冲突，再为同一目录版本显式启动下一批；此操作不触发 Simulation。</p>
    <div class="actions"><button class="primary" :disabled="!canBuild||busy||publishing||!!launch" @click="openBuild">构建分类与语义画像</button><button :disabled="!canBuild||!profile.taxonomy_sha256||busy||publishing||!!launch" @click="updateRules">使用现有规则增量归类</button></div>
  </StatePanel>
  <StatePanel v-if="profile&&verifiedTarget?.dataset_id" title="字段成员与语义覆盖" :empty="false">
    <p v-if="profile.profile_build_plan" class="notice">建设预览 {{profile.profile_build_plan.status}}：目标 {{profile.profile_build_plan.target_count}} 字段；待模型分析 {{profile.profile_build_plan.pending_model_fields}}；定义不足 {{profile.profile_build_plan.pending_definition_unknown}}；不可读 {{profile.profile_build_plan.unavailable}}。分类调用 {{profile.profile_build_plan.taxonomy_model_call?'需要':'可复用'}}，Dataset 语义调用 {{profile.profile_build_plan.dataset_model_call?'需要':'可复用'}}；模型调用数上界 {{profile.profile_build_plan.model_call_upper_bound}}，实际按任务额度分批。目录 SHA {{profile.profile_build_plan.catalog_sha256?.slice(0,12)}}。</p>
    <p class="notice">独立 Dataset 语义：{{profile.individual_dataset_semantics?.status||'NOT_FOUND'}}；语义版本 {{profile.individual_dataset_semantics?.sha256?.slice(0,12)||'无'}}；实测 {{profile.individual_dataset_semantics?.observations_status||'UNKNOWN'}}。</p>
    <p v-if="profile.individual_dataset_semantics?.reason" class="notice">未形成语义主张：{{profile.individual_dataset_semantics.reason}}</p>
    <div v-for="claim in profile.individual_dataset_semantics?.claims||[]" :key="claim.axis" class="notice">{{claim.axis}}：{{claim.statement}}<span class="muted">（{{claim.limitations}}）</span></div>
    <p v-if="profile.field_semantic_coverage" class="notice">逐字段语义 {{profile.field_semantic_coverage.proposed}} / {{profile.field_semantic_coverage.total}}；缺失 {{profile.field_semantic_coverage.missing}}，定义不足 {{profile.field_semantic_coverage.unknown}}，过期 {{profile.field_semantic_coverage.stale}}，不可读 {{profile.field_semantic_coverage.unavailable}}。语义为推断，实测仍未知。</p>
    <form class="actions" @submit.prevent="loadMembers(1)">
      <label>字段搜索 <input v-model="memberSearch" maxlength="200" :disabled="busy||publishing"/></label>
      <label>字段族 <select v-model="memberFamily" :disabled="busy||publishing" @change="loadMembers(1)">
        <option value="">全部</option><option v-for="family in families" :key="family.family_id" :value="family.family_id">{{family.label}} ({{family.member_count}})</option>
      </select></label>
      <button :disabled="busy||publishing">查询成员</button>
    </form>
    <p v-if="members" class="notice">当前目录 {{members.catalog_sha256?.slice(0,12)}}；分类 {{members.taxonomy_status}}；匹配 {{members.total}} 条。</p>
    <div class="actions">
      <button :disabled="busy||!!launch||!selectedFields.length" @click="buildMembers(false)">建设所选字段（{{selectedFields.length}}）</button>
      <button :disabled="busy||!!launch||!memberFamily||classifiedProfiles?.contract!=='classified_profiles_v2'" @click="buildMembers(true)">建设所选字段族</button>
    </div>
    <div v-if="members?.items?.length" class="scroll"><table><thead><tr><th>选择</th><th>字段 / 原始定义</th><th>分类与字段族</th><th>逐字段语义 / 来源</th></tr></thead><tbody>
      <tr v-for="row in members.items" :key="row.id">
        <td><input type="checkbox" :aria-label="'选择字段 '+row.id" v-model="selectedFields" :value="row.id" :disabled="busy||!!launch"/></td>
        <td>{{row.id}}<div class="muted">{{row.description||row.name||'定义缺失'}} · {{row.type||'类型未知'}}</div><div class="muted">定义 SHA {{row.definition_sha256?.slice(0,12)}}</div></td>
        <td>{{row.classification_status}}<div v-for="tag in row.classification" :key="tag.axis+tag.label">{{tag.axis}} / {{tag.label}}</div><div v-if="row.conflicting_axes.length" class="warn-text">冲突 {{row.conflicting_axes.join('、')}}</div></td>
        <td>{{row.semantic_status}}<div v-if="row.semantic_reason" class="muted">{{row.semantic_reason}}</div><div v-for="claim in row.semantic_claims" :key="claim.axis">{{claim.axis}}：{{claim.statement}}<span class="muted">（{{claim.limitations}}）</span></div><div class="muted">语义 SHA {{row.semantic_sha256?.slice(0,12)||'无'}}；观测 {{row.semantic_observations_status}}</div></td>
      </tr>
    </tbody></table></div>
    <p v-else-if="members">没有匹配的字段成员。</p>
    <PaginationControls :result="members" :page-size="memberSize" :busy="busy||publishing" @page="loadMembers" @size="memberSize=$event;loadMembers(1)"/>
  </StatePanel>
  <CognitionLaunchPanel v-if="launch" :scope="scope" :target="launch.target" workflow="data_cognition"
    :catalog-sha="directory?.snapshot_sha256" :expected="launch.expected" :default-field-semantics="true"
    @started="started" @cancel="launch=null"/>
</template>
