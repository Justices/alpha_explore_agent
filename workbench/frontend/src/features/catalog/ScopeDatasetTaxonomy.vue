<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { scopeDatasetMembers } from '../../shared/api/catalog.js'
import DataTable from '../../shared/ui/DataTable.vue'
import PaginationControls from '../../shared/ui/PaginationControls.vue'

const props=defineProps({
  scope:{type:Object,required:true},
  summary:{type:Object,default:null},
  uncategorized:{type:Number,default:null}
})
const emit=defineEmits(['reload','select'])
const statusText={
  NOT_FOUND:'当前范围尚未发布经济分类。',
  INCOMPLETE:'目录不完整，暂时无法计算全范围分类覆盖率。',
  STALE:'目录已变化，原分类无法用于当前范围。',
  UNAVAILABLE:'当前分类证据无法核验，平台归属仍可查看。'
}
const columns=[
  {key:'id',label:'Dataset',required:true},
  {key:'category_id',label:'平台 Category'},
  {key:'classification',label:'经济分类（推断）',required:true},
  {key:'conflicting_axes',label:'冲突轴'}
]
const coverage=computed(()=>props.summary?.coverage)
const percentage=computed(()=>{
  const counts=coverage.value
  return counts?.total ? (counts.classified/counts.total).toLocaleString('zh-CN',{
    style:'percent',maximumFractionDigits:2
  }) : '未知'
})
const choices=computed(()=>[
  ['all','全部',coverage.value?.total],
  ['unclassified','未分类',coverage.value?.unclassified],
  ['conflict','分类冲突',coverage.value?.conflicting],
  ['uncategorized','平台未归属',props.uncategorized]
])
const filter=ref(''),query=ref(''),appliedQuery=ref(''),size=ref(20)
const members=ref(null),busy=ref(false),error=ref(''),expired=ref(false)
let controller=null
function reset(){
  controller?.abort()
  members.value=null
  busy.value=false
  error.value=''
  expired.value=false
  filter.value=''
  query.value=appliedQuery.value=''
}
watch([()=>props.scope,()=>props.summary],reset)
onUnmounted(()=>controller?.abort())

async function load(page,version=''){
  controller?.abort()
  controller=new AbortController()
  const {signal}=controller
  busy.value=true
  error.value=''
  members.value=null
  try{
    const result=await scopeDatasetMembers(props.scope,props.summary,{
      filter:filter.value,page,pageSize:size.value,q:appliedQuery.value,version,signal
    })
    if(!signal.aborted)members.value=result
  }catch(e){
    if(!signal.aborted){
      expired.value=e.status===409
      error.value=e.message
    }
  }finally{
    if(!signal.aborted)busy.value=false
  }
}
function search(){
  appliedQuery.value=query.value.trim()
  load(1)
}
function open(key){
  filter.value=key
  query.value=''
  search()
}
function resize(value){
  size.value=value
  load(1)
}
</script>

<template>
  <section class="scope-classification" aria-label="全范围 Dataset 经济分类">
    <h3>全范围 Dataset 经济分类</h3>
    <div v-if="expired" role="alert" class="actions">
      <span>{{ error }}</span>
      <ElButton @click="emit('reload')">重读分类概览</ElButton>
    </div>
    <p v-else-if="summary?.status!=='PROPOSED'||!coverage" role="status">
      {{ statusText[summary?.status] || '当前目录未提供可核验的分类概览。' }}
    </p>
    <template v-else>
      <p>已有标签 <strong>{{ coverage.classified }} / {{ coverage.total }}</strong> · 覆盖率 {{ percentage }}
        · 规则发现样本 {{ summary.sample_count ?? '未记录' }}</p>
      <p class="muted">覆盖按完整目录中的唯一 Dataset 计算。分类冲突计入已有标签。</p>
      <div class="actions">
        <ElButton v-for="[key,label,count] in choices" :key="key"
          :aria-pressed="filter===key" :type="filter===key?'primary':'default'" @click="open(key)">
          {{ label }} {{ count ?? '未知' }}
        </ElButton>
      </div>
      <OnDemandDetails class="scope-versions" label="查看分类依据与版本">
        <p>目录 SHA <code>{{ summary.catalog_sha256 }}</code></p>
        <p>分类 SHA <code>{{ summary.sha256 }}</code></p>
        <p>规则 SHA <code>{{ summary.profile.rule_version }}</code></p>
        <p v-for="claim in summary.profile.semantic_claims" :key="claim.axis">
          {{ claim.axis }} · {{ claim.statement }}（{{ claim.limitations }}）
        </p>
      </OnDemandDetails>
      <template v-if="filter">
        <form class="actions" @submit.prevent="search">
          <label>成员搜索 <ElInput type="search" clearable v-model="query" maxlength="200" placeholder="ID、名称、分类轴或标签" /></label>
          <ElButton type="primary" native-type="submit" :disabled="busy">搜索成员</ElButton>
          <ElButton @click="reset">收起成员</ElButton>
        </form>
        <p v-if="busy" role="status">正在读取成员…</p>
        <ElAlert v-else-if="error" type="error" :closable="false" show-icon :title="error" />
        <template v-else-if="members">
          <DataTable stack-on-mobile v-if="members.items.length" :columns="columns" :rows="members.items"
            layout-key="scope-dataset-members" label="全范围分类成员">
            <template #cell-id="{row}">
              <ElButton @click="emit('select',row.id)">{{ row.id }}</ElButton>
              <div class="muted">{{ row.name }}</div>
            </template>
            <template #cell-category_id="{row}">{{ row.category_id ?? '未归属' }}</template>
            <template #cell-classification="{row}">
              <span v-if="row.classification_status==='UNCLASSIFIED'">未分类</span>
              <div v-for="tag in row.classification" :key="JSON.stringify([tag.axis,tag.label])">
                {{ tag.axis }} · {{ tag.label }}
              </div>
            </template>
            <template #cell-conflicting_axes="{row}">{{ row.conflicting_axes.join('、') || '—' }}</template>
          </DataTable>
          <p v-else>没有符合当前筛选条件的 Dataset。</p>
          <PaginationControls :result="members" :page-size="size" :busy="busy"
            @page="load($event,members.version)" @size="resize" />
        </template>
      </template>
    </template>
  </section>
</template>

<style scoped>
.scope-classification{margin:12px 17px;padding:14px;border:1px solid var(--line);border-radius:8px}
.scope-classification h3{margin:0}
.scope-classification p,.scope-versions{margin:10px 0;overflow-wrap:anywhere}
</style>
