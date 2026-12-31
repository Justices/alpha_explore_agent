<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton } from 'element-plus'
import { previewDiagnosticFill, startDiagnosticFill, readPrestudyReceipt } from '../api/prestudy.js'
import { useWorkbenchStore } from '../state/workbench.js'
import { rejectedSubmission } from '../api/http.js'
import OnDemandDetails from '../ui/OnDemandDetails.vue'
import {confirmAction} from '../ui/confirm.js'
import { diagnosticPending, confirmedDiagnostic } from './diagnostic-pending.js'
import { conditionText, dimensions, reasonText, statusText } from './field-diagnostics.js'

const props=defineProps({row:{type:Object,required:true},scope:Object})
const store=useWorkbenchStore()
const progress=props.row.diagnostic_progress
const location=props.row.scope??props.scope??props.row
const target={
  region:location.region,delay:Number(location.delay),universe:location.universe,
  dataset_id:props.row.dataset_id,field_id:props.row.field_id??props.row.id,
  target_sha256:progress.target_sha256,requested:progress.missing.map(item=>item.key).sort().join(','),
}
const plan=ref(null),busy=ref(false),error=ref(''),taskId=ref(''),uncertain=ref(false)
const pending=diagnosticPending(store)
const operationId=ref(null)
const controller=new AbortController()
async function lookup(){
  if(busy.value)return
  busy.value=true
  try {
    const receipt=await readPrestudyReceipt(operationId.value,{signal:controller.signal})
    const original=confirmedDiagnostic(pending.find(target),receipt)
    if(!original.accepted || (!original.task_id&&!original.deleted))throw new Error('补测目标尚未确认受理')
    taskId.value=original.task_id
    error.value=original.deleted?'原补测任务已删除。':'';uncertain.value=false
    pending.resolve(operationId.value)
  }catch(e){if(!controller.signal.aborted){error.value=e.message;uncertain.value=true}}
  finally{busy.value=false}
}
const groups=computed(()=>dimensions.map(({key,name})=>({
  name,conditions:(plan.value?.missing||[]).filter(item=>item.dimension===key)
    .map(item=>conditionText(key,item.parameter))
})).filter(group=>group.conditions.length))
const canStart=computed(()=>plan.value?.missing.length>0 && store.credentials?.configured && store.credentials.pending_scope &&
  !busy.value && !uncertain.value && !error.value && !taskId.value)

onMounted(async()=>{
  try{operationId.value=pending.find(target)?.operation_id}
  catch(e){error.value=e.message;return}
  if(operationId.value)return lookup()
  if(!target.target_sha256 || !store.credentials?.configured)return
  busy.value=true
  try{
    plan.value=await previewDiagnosticFill(target,controller.signal)
  }catch(e){if(!controller.signal.aborted)error.value=e.message}
  finally{busy.value=false}
})
onBeforeUnmount(()=>controller.abort())

async function submit(){
  if(!canStart.value)return
  const count=plan.value.missing.length
  const ok=await confirmAction({
    title:'授权真实诊断回测',
    message:'确认授权在 BRAIN 执行真实诊断回测？只补测当前字段缺失的条件，已测条件不重跑，原任务保留。不会调用研究模型或提交 Alpha。',
    details:[
      {label:'范围',value:[target.region,'D'+target.delay,target.universe].filter(Boolean).join(' / ')},
      {label:'Dataset / Field',value:target.dataset_id+' / '+target.field_id,mono:true},
      {label:'补测上限',value:'最多 '+count+' 条表达式 · 占用 1 个共享槽位'}
    ],
    tone:'warning',
    confirmText:'授权并启动补测'
  })
  if(!ok||!canStart.value||controller.signal.aborted)return
  busy.value=true
  try{
    operationId.value=pending.begin(target,plan.value)
    const receipt=await startDiagnosticFill(target,{...plan.value,operation_id:operationId.value})
    pending.resolve(operationId.value)
    taskId.value=receipt.task_id
  }catch(e){
    error.value=e.message
    if(operationId.value){
      if(!rejectedSubmission(e))uncertain.value=true
      else pending.resolve(operationId.value)
    }
  }finally{busy.value=false}
}
</script>

<template>
  <section class="fd-fill" aria-label="六维诊断完成度">
    <div class="fd-fill-line">
      <strong v-if="progress.status==='COMPLETE'" class="fd-complete">六维诊断条件已齐全</strong>
      <strong v-else-if="progress.status==='UNSUPPORTED'">当前字段类型不支持六维诊断</strong>
      <strong v-else class="fd-warning">六维诊断未完成</strong>
      <span v-if="progress.total">已覆盖 {{progress.measured+progress.catalog}} / {{progress.total}} 个条件
        · 实测 {{progress.measured}} · 目录 {{progress.catalog}}</span>
      <span v-if="progress.blocked">{{progress.blocked}} 个条件暂不能补测</span>
      <ElButton v-if="canStart" type="primary" @click="submit">一键补测缺失维度（{{plan.missing.length}} 条）</ElButton>
    </div>
    <p v-if="busy" role="status">{{plan?'正在提交补测，请勿重复操作…':'正在核对本地历史观测和在途提交…'}}</p>
    <p v-if="error" role="alert" class="fd-warning">{{error}}</p>
    <OnDemandDetails v-if="progress.conditions?.length" label="核对每项条件的复用与补测依据">
      <p v-for="condition in plan?.conditions??progress.conditions" :key="condition.key">
        {{ conditionText(condition.dimension,condition.parameter) }}
        <span v-if="condition.original_status"> · 原观测 {{statusText(condition.original_status)}}{{condition.original_fresh===false?'（已过期）':''}}</span>
        · {{reasonText(condition.current_reason)}}
      </p>
    </OnDemandDetails>
    <p v-if="uncertain">
      <ElButton :disabled="busy" @click="lookup">核对补测回执</ElButton>
      <RouterLink to="/prestudy">查看全部补测待办</RouterLink>
    </p>
    <p v-if="taskId" role="status">
      {{uncertain?'受理状态未确认，请先核对任务，避免重复提交。':'补测任务已受理，完成后请查看新任务的诊断结果。'}}
      <RouterLink :to="{name:'task-detail',params:{taskId}}">{{uncertain?'核对补测任务':'查看补测任务'}}</RouterLink>
    </p>
    <template v-else-if="!error && !busy && progress.status==='INCOMPLETE'">
      <OnDemandDetails v-if="canStart" class="fd-missing" :label="'待补测 '+plan.missing.length+' 条 · 查看条件'">
        <p v-for="group in groups" :key="group.name"><b>{{group.name}}</b> · {{group.conditions.join('、')}}</p>
      </OnDemandDetails>
      <p v-else-if="target.delay!==1">仅 D1 支持补测。</p>
      <p v-else-if="!store.credentials?.configured">请先配置 BRAIN 凭证。</p>
      <p v-else-if="plan">当前已无可追加的条件，请刷新字段画像核对最新证据。</p>
      <p v-else-if="progress.blocked">无可直接补测的条件，请核对下方各维度的观测和未测原因。</p>
      <p v-else>当前账号或字段定义无法核验，请刷新字段目录。</p>
    </template>
  </section>
</template>

<style scoped>
.fd-fill{padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:var(--panel);font-size:13px}
.fd-fill-line{display:flex;align-items:center;flex-wrap:wrap;gap:6px 16px;color:#c0cde0}
.fd-fill-line strong{font-size:14px}
.fd-fill-line .el-button{margin-left:auto}
.fd-complete{color:var(--teal)}
.fd-fill .fd-missing,.fd-fill p{margin:5px 0 0}
.fd-missing b{color:#c0cde0}
@media(max-width:560px){.fd-fill-line .el-button{width:100%;margin:5px 0 0}}
</style>
