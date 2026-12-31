<script setup>
import { computed, ref } from 'vue'
import { ElAlert, ElButton, ElOption, ElOptionGroup, ElSegmented, ElTag } from 'element-plus'
import 'element-plus/es/components/segmented/style/css'
import { classificationGraph } from '../../shared/api/data-intelligence.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import CopyText from '../../shared/ui/CopyText.vue'
import SelectField from '../../shared/ui/SelectField.vue'
import { useLatestRead } from '../../shared/state/useLatestRead.js'
import { buildGraphLayout, edgeTypeLabel } from './graph-layout.js'

const props=defineProps({scope:Object,categories:Array,datasets:Array})
const emit=defineEmits(['dataset','field'])
const {result:graph,error,loading,read,reset}=useLatestRead()
const target=ref(null),axis=ref(''),axes=ref([]),edgeFilter=ref('all')
const viewMode=ref('both'),selectedEdge=ref(null)
const viewOptions=[{label:'组合视图',value:'both'},{label:'仅图谱',value:'graph'},{label:'仅表格',value:'table'}]
const offsets=ref([0]),page=ref(0)
const labels=computed(()=>Object.fromEntries((graph.value?.nodes||[]).map(node=>[node.id,node.label])))
const visibleEdges=computed(()=>{
  const edges=graph.value?.edges||[]
  if(edgeFilter.value==='proposed')return edges.filter(edge=>edge.status==='PROPOSED')
  if(edgeFilter.value==='all')return edges
  return edges.filter(edge=>edge.type===edgeFilter.value)
})
const layout=computed(()=>buildGraphLayout(graph.value?.nodes||[],visibleEdges.value))
function shortLabel(value,limit=26){
  const text=String(value||'')
  return text.length>limit?text.slice(0,limit-1)+'…':text
}
function select(value){
  reset()
  selectedEdge.value=null
  target.value=value.datasetId
    ? {key:'dataset:'+value.datasetId,datasetId:value.datasetId}
    : {key:'category:'+value.categoryId,categoryId:value.categoryId}
  axis.value=''
  axes.value=[]
  edgeFilter.value='all'
}
async function load(index=0,offset=0,version=null){
  if(!target.value)return
  selectedEdge.value=null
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
    <SelectField v-if="graph" label="关系类型" v-model="edgeFilter" @change="selectedEdge=null">
      <ElOption value="all" label="全部关系" />
      <ElOption value="PLATFORM_CONTAINS" label="平台归属" />
      <ElOption value="CLASSIFIED_AS" label="研究分类" />
      <ElOption value="MEMBER_OF" label="字段族归属" />
      <ElOption value="proposed" label="关系假设" />
    </SelectField>
    <ElButton type="primary" :disabled="!target || loading" @click="load()">{{ graph?'重新读取第一页':'查询图谱' }}</ElButton>
    <ElSegmented v-if="graph" v-model="viewMode" :options="viewOptions" aria-label="图谱展示模式" class="graph-mode-switch" />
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
      <p class="mono">Catalog SHA <CopyText v-if="graph.catalog_sha256" :value="graph.catalog_sha256" label="复制 Catalog SHA" /><span v-else>未知</span></p>
      <p class="mono">Taxonomy SHA <CopyText v-if="graph.taxonomy_sha256" :value="graph.taxonomy_sha256" label="复制 Taxonomy SHA" /><span v-else>未发布</span></p>
    </OnDemandDetails>

    <section v-if="viewMode!=='table' && layout.root" class="graph-canvas-wrap" aria-label="关系拓扑图">
      <div class="graph-legend">
        <span class="legend-item"><i class="dot dot-contains"></i>平台归属</span>
        <span class="legend-item"><i class="dot dot-classified"></i>研究分类</span>
        <span class="legend-item"><i class="dot dot-member"></i>字段族</span>
        <span class="legend-item"><i class="dot dot-proposed"></i>待验证假设（虚线）</span>
      </div>
      <div class="scroll graph-svg-scroll">
        <svg :viewBox="`0 0 ${layout.width} ${layout.height}`" class="graph-svg" role="img" :aria-label="layout.root.label+' 关系拓扑图'">
          <path v-for="link in layout.links" :key="link.key" :d="link.d" fill="none"
            :stroke="link.color" :stroke-width="selectedEdge===link.edge?2.6:1.6"
            :stroke-dasharray="link.dashed?'5 4':undefined" class="graph-edge"
            @click="selectedEdge=link.edge" />
          <g class="graph-node graph-node-root" :transform="`translate(${layout.root.x-96}, ${layout.root.y-20})`">
            <rect width="184" height="40" rx="8" />
            <text x="92" y="25" text-anchor="middle">{{ shortLabel(layout.root.label, 22) }}</text>
            <title>{{ layout.root.label }}</title>
          </g>
          <g v-for="node in layout.targets" :key="node.id"
            class="graph-node graph-node-target"
            :class="{ 'is-selected': selectedEdge?.target===node.id }"
            :transform="`translate(${node.x-10}, ${node.y-16})`"
            tabindex="0" role="button" :aria-label="'查看节点 '+node.label"
            @click="selectedEdge=layout.links.find(link=>link.target.id===node.id)?.edge || null"
            @keydown.enter.prevent="selectedEdge=layout.links.find(link=>link.target.id===node.id)?.edge || null"
            @keydown.space.prevent="selectedEdge=layout.links.find(link=>link.target.id===node.id)?.edge || null">
            <rect width="232" height="32" rx="6" />
            <text x="12" y="21">{{ shortLabel(node.label, 28) }}</text>
            <title>{{ node.label }}</title>
          </g>
        </svg>
      </div>
      <div v-if="selectedEdge" class="graph-inspector">
        <div class="graph-inspector-head">
          <strong>{{ labels[selectedEdge.target] || selectedEdge.target }}</strong>
          <ElTag :type="selectedEdge.status==='PROPOSED'?'warning':'info'" round size="small">{{ edgeTypeLabel(selectedEdge) }}</ElTag>
          <ElButton v-if="selectedEdge.type==='PLATFORM_CONTAINS'" size="small" type="primary"
            :disabled="!labels[selectedEdge.target]" @click="drill(selectedEdge)">
            {{ target.categoryId?'下钻 Dataset':'查看字段' }}
          </ElButton>
          <ElButton size="small" text @click="selectedEdge=null">收起</ElButton>
        </div>
        <p v-if="selectedEdge.mechanism || selectedEdge.verification_question || selectedEdge.limitations">
          {{ [selectedEdge.mechanism, selectedEdge.verification_question, selectedEdge.limitations].filter(Boolean).join(' · ') }}
        </p>
        <p v-if="selectedEdge.sha256" class="muted">证据 SHA <CopyText :value="selectedEdge.sha256" label="复制证据 SHA" /></p>
      </div>
      <p v-if="layout.truncated" class="muted graph-note">拓扑图最多展示前 24 条边，完整关系请查下方明细表。</p>
    </section>

    <template v-if="viewMode!=='graph'">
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
              <OnDemandDetails v-if="edge.sha256" label="证据 SHA-256"><CopyText :value="edge.sha256" label="复制证据 SHA-256" /></OnDemandDetails>
            </td>
            <td class="wrap">{{ edge.rule_ids?.join('、') || '—' }}</td>
            <td class="wrap">{{ [edge.mechanism,edge.verification_question,edge.limitations].filter(Boolean).join(' · ') || '—' }}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-else class="notice">当前页没有符合筛选条件的关系。</p>
    </template>
    <div class="form-row">
      <ElButton :disabled="page<=0" @click="load(page-1,offsets[page-1],graph.version)">上一页</ElButton>
      <span>成员页 {{ page+1 }} · 偏移 {{ graph.offset }}</span>
      <ElButton :disabled="graph.next_offset==null" @click="load(page+1,graph.next_offset,graph.version)">下一页成员</ElButton>
    </div>
  </template>
</template>

<style scoped>
.graph-mode-switch{--el-segmented-item-selected-color:var(--text-on-accent);--el-segmented-bg-color:var(--bg-sunken);min-height:34px}
.graph-canvas-wrap{margin:0 17px 14px;padding:12px 14px;border:1px solid var(--border-subtle);border-radius:var(--radius-lg);background:var(--bg-sunken)}
.graph-legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--text-secondary);margin-bottom:8px}
.legend-item{display:inline-flex;align-items:center;gap:6px}
.dot{width:10px;height:4px;border-radius:2px;display:inline-block}
.dot-contains{background:var(--color-primary)}
.dot-classified{background:var(--color-info)}
.dot-member{background:#b4a7f5}
.dot-proposed{background:var(--color-warning)}
.graph-svg-scroll{max-height:460px}
.graph-svg{width:100%;min-width:640px;height:auto;display:block}
.graph-edge{cursor:pointer;transition:stroke-width .15s}
.graph-node rect{fill:var(--bg-surface);stroke:var(--border-default);stroke-width:1.2}
.graph-node-root rect{fill:var(--color-primary-soft);stroke:var(--color-primary);stroke-width:1.6}
.graph-node-root text{fill:var(--text-primary);font-size:13px;font-weight:650}
.graph-node-target{cursor:pointer}
.graph-node-target text{fill:var(--text-regular);font-size:12px;font-family:var(--font-mono)}
.graph-node-target:hover rect,.graph-node-target.is-selected rect{stroke:var(--color-primary);fill:var(--bg-active-soft)}
.graph-node-target:focus-visible{outline:none}
.graph-node-target:focus-visible rect{stroke:var(--color-primary);stroke-width:2}
.graph-inspector{margin-top:10px;padding:10px 12px;border-top:1px solid var(--border-subtle);display:grid;gap:6px;font-size:13px}
.graph-inspector-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.graph-inspector p{margin:0}
.graph-note{font-size:12px;margin:8px 0 0}
@media(max-width:680px){.graph-canvas-wrap{margin:0 12px 12px;padding:10px}}
</style>
