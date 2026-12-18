<script setup>
import { computed, ref } from 'vue'
import { ElAlert, ElButton, ElOption, ElOptionGroup } from 'element-plus'
import { classificationGraph } from '../../shared/api/data-intelligence.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import SelectField from '../../shared/ui/SelectField.vue'
import { useLatestRead } from '../../shared/state/useLatestRead.js'

const props=defineProps({scope:Object,categories:Array,datasets:Array})
const emit=defineEmits(['dataset','field'])
const {result:graph,error,loading,read,reset}=useLatestRead()
const target=ref(null),axis=ref(''),axes=ref([]),edgeFilter=ref('all')
const offsets=ref([0]),page=ref(0)
const labels=computed(()=>Object.fromEntries((graph.value?.nodes||[]).map(node=>[node.id,node.label])))
const visibleEdges=computed(()=>{
  const edges=graph.value?.edges||[]
  if(edgeFilter.value==='proposed')return edges.filter(edge=>edge.status==='PROPOSED')
  if(edgeFilter.value==='all')return edges
  return edges.filter(edge=>edge.type===edgeFilter.value)
})
function select(value){
  reset()
  target.value=value.datasetId
    ? {key:'dataset:'+value.datasetId,datasetId:value.datasetId}
    : {key:'category:'+value.categoryId,categoryId:value.categoryId}
  axis.value=''
  axes.value=[]
  edgeFilter.value='all'
}
async function load(index=0,offset=0,version=null){
  if(!target.value)return
  const result=await read(signal=>classificationGraph(props.scope,{
    categoryId:target.value.categoryId,datasetId:target.value.datasetId,axis:axis.value,offset,version,limit:12,signal
  }))
  if(!result)return
  page.value=index
  offsets.value=[...offsets.value.slice(0,index),offset]
  if(!axis.value){
    const names=result.nodes.map(node=>node.axis).filter(Boolean)
    axes.value=[...new Set([...axes.value,...names])].sort()
  }
}
function open(value){
  select(value)
  return load()
}
function drill(edge){
  const id=labels.value[edge.target]
  if(edge.type!=='PLATFORM_CONTAINS'||!id)return
  if(target.value.categoryId)emit('dataset',id)
  else emit('field',target.value.datasetId,id)
}
defineExpose({open})
</script>

<template>
  <div class="form-row">
    <SelectField label="图谱对象" :model-value="target" value-key="key" filterable
      placeholder="选择 Category 或 Dataset" @update:model-value="select">
      <ElOptionGroup v-if="categories.length" label="Category">
        <ElOption v-for="row in categories" :key="'category:'+row.id"
          :value="{key:'category:'+row.id,categoryId:row.id}" :label="'Category · '+(row.name||row.id)"/>
      </ElOptionGroup>
      <ElOptionGroup v-if="datasets.length" label="Dataset">
        <ElOption v-for="row in datasets" :key="'dataset:'+row.id"
          :value="{key:'dataset:'+row.id,datasetId:row.id}" :label="'Dataset · '+row.id"/>
      </ElOptionGroup>
    </SelectField>
    <SelectField v-if="axes.length" label="分类轴" v-model="axis" :disabled="loading" @change="load()"
      empty-label="全部分类轴" filterable>
      <ElOption v-for="name in axes" :key="name" :value="name" :label="name" />
    </SelectField>
    <SelectField v-if="graph" label="关系类型" v-model="edgeFilter">
      <ElOption value="all" label="全部关系" />
      <ElOption value="PLATFORM_CONTAINS" label="平台归属" />
      <ElOption value="CLASSIFIED_AS" label="研究分类" />
      <ElOption value="MEMBER_OF" label="字段族归属" />
      <ElOption value="proposed" label="关系假设" />
    </SelectField>
    <ElButton type="primary" :disabled="!target || loading" @click="load()">{{ graph?'重新读取第一页':'查询图谱' }}</ElButton>
  </div>
  <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
  <p v-else-if="loading" class="notice" role="status">正在读取关系图谱…</p>
  <p v-else-if="!graph" class="notice">选择一个类别或数据集查看其关系，也可以从分类概览或数据集画像打开图谱。</p>
  <template v-else>
    <div class="profile-counts">
      <span>成员 <strong>{{ graph.member_count }}</strong></span>
      <span>分类状态 <strong>{{ graph.taxonomy_status || '未知' }}</strong></span>
      <span>关系假设 <strong>{{ graph.proposed_relationship_count ?? '未知' }}</strong></span>
      <span>被截断分类边 <strong>{{ graph.omitted_classification_edges }}</strong></span>
    </div>
    <p class="notice">平台归属是平台事实。CLASSIFIED_AS 为研究分类推断，PROPOSED 为待验证假设，不能据此推断相关性、领先滞后或因果关系。</p>
    <OnDemandDetails label="查看目录与分类版本">
      <p class="mono">Catalog SHA {{ graph.catalog_sha256 || '未知' }}</p>
      <p class="mono">Taxonomy SHA {{ graph.taxonomy_sha256 || '未发布' }}</p>
    </OnDemandDetails>
    <div v-if="visibleEdges.length" class="scroll" role="region" aria-label="图谱关系明细" tabindex="0">
      <table aria-label="分类关系图谱">
        <thead><tr><th>来源节点</th><th>关系</th><th>目标节点</th><th>操作</th><th>证据</th><th>规则</th><th>关系说明 / 局限</th></tr></thead>
        <tbody><tr v-for="(edge,index) in visibleEdges" :key="edge.source+edge.type+edge.target+index">
          <td class="wrap">{{ labels[edge.source] || edge.source }}</td>
          <td>{{ edge.type }}<div v-if="edge.status==='PROPOSED'" class="warn-text">待验证假设</div></td>
          <td class="wrap">{{ labels[edge.target] || edge.target }}</td>
          <td>
            <ElButton v-if="edge.type==='PLATFORM_CONTAINS'" :disabled="!labels[edge.target]" @click="drill(edge)">
              {{ target.categoryId?'下钻 Dataset':'查看字段' }}
            </ElButton>
          </td>
          <td class="wrap">{{ edge.evidence_kind || '未知' }}
            <OnDemandDetails v-if="edge.sha256" label="证据 SHA-256"><span class="mono">{{ edge.sha256 }}</span></OnDemandDetails>
          </td>
          <td class="wrap">{{ edge.rule_ids?.join('、') || '—' }}</td>
          <td class="wrap">{{ [edge.mechanism,edge.verification_question,edge.limitations].filter(Boolean).join(' · ') || '—' }}</td>
        </tr></tbody>
      </table>
    </div>
    <p v-else class="notice">当前页没有符合筛选条件的关系。</p>
    <div class="form-row">
      <ElButton :disabled="page<=0" @click="load(page-1,offsets[page-1],graph.version)">上一页</ElButton>
      <span>成员页 {{ page+1 }} · 偏移 {{ graph.offset }}</span>
      <ElButton :disabled="graph.next_offset==null" @click="load(page+1,graph.next_offset,graph.version)">下一页成员</ElButton>
    </div>
  </template>
</template>
