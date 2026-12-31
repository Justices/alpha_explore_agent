<script setup>
import {computed, onUnmounted, ref, watch} from 'vue'
import {ElAlert, ElButton, ElDialog, ElTag} from 'element-plus'
import 'element-plus/es/components/dialog/style/css'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {databasePage, deleteDatabaseTask, exportDatabaseRecord} from '../../shared/api/database.js'
import {localTime, simulationStatusLabel, statusLabel} from '../../shared/ui/research-labels.js'
import CopyText from '../../shared/ui/CopyText.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import DataTable from '../../shared/ui/DataTable.vue'

const areas = {
  tasks:'任务', pending:'待核对', batches:'批次', cases:'案例', events:'事件', usage:'模型用量',
  simulations:'回测结果', reviews:'审核历史', latest:'最新审核', plans:'计划', diagnostics:'诊断',
  profiles:'画像版本', scopes:'可选范围', datasets:'数据集', fields:'字段', themes:'主题', operators:'操作符'
}
const fields = {
  workflow:'流程', mode:'模式', generation:'启动代次', slots:'申请槽位', reserved_slots:'当前预约槽位', pending_groups:'待核对组',
  launch_status:'启动状态', stop_requested_at:'请求停止时间', source_alpha_id:'来源 Alpha',
  dataset_id:'数据集', region:'区域', universe:'股票池', delay:'延迟', batch_id:'批次', round_no:'轮次',
  attempt_no:'尝试', kind:'类型', generation_cursor:'生成进度', attribution:'归因', reason:'原因',
  stage:'阶段', seq:'序号', members:'成员', group_key:'表达式组', status:'处理状态', attempt_status:'最近提交状态', location:'确认地址',
  session_status:'会话', tagged:'标签已核验', preferred:'优选记录', review_no:'审核轮次', publication_no:'发布序号',
  input:'输入 token',output:'输出 token',duration_ms:'耗时（毫秒）',
  sharpe:'Sharpe',fitness:'Fitness',turnover:'换手率',prod_corr:'生产相关',self_corr:'自相关',
  dimension:'诊断维度',long_count:'多头数',short_count:'空头数',ttl_days:'有效天数',expires_at:'有效期至',
  position:'位置',target_count:'目标数',simulation_limit:'回测上限',name:'名称',category:'分类',
  instrument_type:'资产类型',neutralizations:'中性化选项',scopes:'适用流程',definition:'定义',
  multiplier:'倍率',power_pool:'Power Pool',start_date:'开始日期',end_date:'结束日期',
  requirements:'主题要求',recommendations:'推荐数据集',
  field_count:'平台字段数',cached_field_count:'缓存字段数',fields_status:'字段目录状态',
  fields_observed_at:'字段采集时间',observed_at:'目录采集时间',alpha_count:'Alpha 数量',type:'字段类型',coverage:'覆盖率',description:'说明',diagnostic_at:'诊断时间'
}
const columns = [
  {key:'label',label:'对象',required:true},{key:'state',label:'状态',required:true},
  {key:'summary',label:'关键信息'}, {key:'stamp',label:'记录时间'}, {key:'actions',label:'操作',required:true}
]
const store = useWorkbenchStore()
const area = ref('tasks'), task = ref(''), taskName = ref(''), offset = ref(0)
const data = ref(null), busy = ref(false), error = ref(''), message = ref(''), actionError = ref('')
const selected = ref(null), deleting = ref(false), cancel = ref(null)
const areaGroups = [
  { label: '执行与任务', keys: ['tasks','pending','batches','cases','events','usage'] },
  { label: '结果与审核', keys: ['simulations','reviews','latest','plans'] },
  { label: '数据与目录', keys: ['diagnostics','profiles','scopes','datasets','fields','themes','operators'] }
]
const taskAreas = ['pending','batches','cases','events','usage','simulations','reviews','latest','diagnostics']
const groupedTabs = computed(() =>
  areaGroups
    .map(group => ({ label: group.label, keys: group.keys.filter(key => !task.value || taskAreas.includes(key)) }))
    .filter(group => group.keys.length)
)
let controller
function show(value) {
  if(Array.isArray(value))return value.map(show).join('、') || '无'
  if(typeof value==='object' && value)return value.dataset_id || value.id || JSON.stringify(value)
  if(value === true)return '是'
  if(value === false)return '否'
  return typeof value==='string' ? statusLabel(value) : String(value)
}
function recordState(row) {
  if (area.value==='tasks') return statusLabel(row.state)
  if (['simulations','pending'].includes(area.value) && row.attrs.status) return simulationStatusLabel(row.attrs)
  return show(row.state)
}
function details(row) {
  const values=Object.entries(row.attrs).filter(([key,value])=>fields[key] && value != null)
  if (['simulations','pending'].includes(area.value) && row.attrs.status && row.state!==row.attrs.status)
    values.unshift(['attempt_status',show(row.state)])
  return values
}
async function load(){
  controller?.abort()
  const current = controller = new AbortController()
  busy.value = true
  data.value = null
  error.value = actionError.value = ''
  try {
    const result = await databasePage(area.value, task.value, offset.value, current.signal)
    if (controller === current) data.value = result
  } catch (e) {
    if (controller === current && e.name !== 'AbortError') error.value = e.message
  } finally {
    if (controller === current) busy.value = false
  }
}
watch([area,task,offset,()=>store.refreshVersion],load,{immediate:true})
onUnmounted(()=>controller?.abort())
function jump(next, row){
  if (row) {task.value = row.task; taskName.value = row.label}
  if (next === 'tasks') {task.value = ''; taskName.value = ''}
  area.value = next
  offset.value = 0
  message.value = ''
}
async function download(id){
  actionError.value = ''
  const signal=controller.signal
  try {await exportDatabaseRecord(id, undefined, signal)}
  catch (e) {if(!signal.aborted)actionError.value = e.message}
}
async function remove(){
  deleting.value = true
  try {
    const result = await deleteDatabaseTask(selected.value)
    message.value = result.cleanup === 'completed' ? '任务已删除，专属附件已清理' : '任务已删除，附件待核对'
    selected.value = null
    if (data.value.rows.length === 1 && offset.value) offset.value -= 25
    else await load()
  } catch (e) {
    selected.value = null
    actionError.value = e.message
  } finally {deleting.value = false}
}
</script>

<template>
  <section class="panel filters">
    <div class="panel-head">
      <div v-if="task"><ElButton link @click="jump('tasks')">返回全部任务</ElButton> / {{taskName}}</div>
      <h2 v-else>数据库记录</h2>
      <div class="actions" v-if="data">
        <ElTag type="info">{{data.source}} · PostgreSQL 研究库</ElTag>
        <RouterLink v-if="data.manual" to="/records">维护人工记录</RouterLink>
        <ElButton link @click="download('manual')">导出人工记录</ElButton>
      </div>
    </div>
    <nav aria-label="研究库分类" class="grouped-choices">
      <div v-for="group in groupedTabs" :key="group.label" class="choice-group">
        <span class="choice-group-label">{{group.label}}</span>
        <div class="choices">
          <ElButton v-for="key in group.keys" :key="key" :aria-pressed="area===key" :type="area===key?'primary':'default'"
                    size="small" @click="jump(key)">{{areas[key]}}</ElButton>
        </div>
      </div>
    </nav>
    <p v-if="area==='latest'||area==='reviews'">此处保留审核时的结论。当前资格还需核对最新规则和平台证据。</p>
    <p v-if="area==='themes'">推荐清单按平台原件展示，可能包含当前目录以外的数据集。</p>
    <p v-if="area==='pending'">发送状态未明的组仍占用容量。请核对原回执，避免重复发送。</p>
    <p v-if="area==='diagnostics'">诊断只用于了解字段特征，独立于生产回测成果。</p>
    <ElAlert v-if="actionError" type="error" :title="actionError" show-icon :closable="false"/>
    <ElAlert v-if="message" type="success" :title="message" show-icon :closable="false"/>
  </section>
  <StatePanel :title="areas[area]" :error="error" :loading="busy" :empty="!data?.rows?.length">
    <template #actions>
      <div class="actions">
        <ElButton :disabled="busy || !offset" @click="offset-=25">上一页</ElButton>
        <span>第 {{offset/25+1}} 页</span>
        <ElButton :disabled="busy || !data?.more" @click="offset+=25">下一页</ElButton>
      </div>
    </template>
    <DataTable v-if="data" stack-on-mobile :label="areas[area]" :columns="columns" :rows="data.rows" row-key="identity">
      <template #cell-label="{row}"><b>{{row.label}}</b></template>
      <template #cell-state="{row}"><ElTag :type="['UNKNOWN','CONFLICT','unresolved','expired'].includes(row.state)?'warning':'info'">{{recordState(row)}}</ElTag></template>
      <template #cell-summary="{row}">
        <div class="summary">
          <span v-for="[key,value] in details(row).slice(0,3)" :key="key">{{fields[key]}} {{show(value)}}</span>
        </div>
      </template>
      <template #cell-stamp="{row}">{{row.stamp?localTime(row.stamp):'—'}}</template>
      <template #cell-actions="{row}">
        <div class="actions">
          <RouterLink v-if="area==='tasks'" :to="{name:'task-detail',params:{taskId:row.task}}">查看任务</RouterLink>
          <ElButton v-if="area==='tasks'" link type="primary" @click="jump('batches',row)">查看批次</ElButton>
          <ElButton v-if="data.export && row.proof" link @click="download(row.proof)">导出原件</ElButton>
          <ElButton v-if="data.cleanup && row.attrs.can_delete" type="danger" link @click="selected=row">删除</ElButton>
        </div>
      </template>
      <template #detail="{row}">
        <details><summary>查看明细</summary>
          <dl><div v-for="[key,value] in details(row)" :key="key"><dt>{{fields[key]}}</dt><dd>{{show(value)}}</dd></div>
            <div><dt>记录编号</dt><dd><CopyText :value="row.identity" label="复制记录编号" /></dd></div>
          </dl>
        </details>
      </template>
    </DataTable>
  </StatePanel>
  <ElDialog :model-value="!!selected" title="确认删除数据库任务" width="min(440px,92vw)" :show-close="false"
            :close-on-click-modal="false" :close-on-press-escape="!deleting" @opened="cancel?.$el?.focus()" @close="selected=null">
    <p>将删除任务「{{selected?.label}}」并清理专属附件。共享研究证据和回执继续保留。</p>
    <template #footer>
      <ElButton ref="cancel" :disabled="deleting" @click="selected=null">取消</ElButton>
      <ElButton type="danger" :loading="deleting" @click="remove">确认删除</ElButton>
    </template>
  </ElDialog>
</template>

<style scoped>
.filters{display:grid;gap:12px}
.grouped-choices{display:grid;gap:8px;padding:0 17px 12px}
.choice-group{display:grid;grid-template-columns:84px minmax(0,1fr);gap:8px;align-items:center}
.choice-group-label{font-size:12px;color:var(--text-secondary);font-weight:600}
.choices,.actions,.summary{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}
.choices .el-button,.actions .el-button{margin:0}
.summary{max-width:340px;white-space:normal;overflow-wrap:anywhere}
.summary span,dt,.filters p{font-size:13px;color:var(--muted)}
.filters p{margin:0}
details{white-space:normal;overflow-wrap:anywhere}
summary{cursor:pointer;color:var(--teal)}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,215px),1fr));gap:12px}
dd{margin:0}
@media(max-width:680px){.grouped-choices{padding:0 12px 10px}.choice-group{grid-template-columns:minmax(0,1fr);gap:4px}.actions{gap:4px}.panel-head{align-items:flex-start;flex-wrap:wrap;gap:10px}.summary{display:grid}}
</style>
