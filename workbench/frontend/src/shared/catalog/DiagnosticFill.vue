<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton } from 'element-plus'
import { previewDiagnosticFill, startDiagnosticFill } from '../api/prestudy.js'
import { useWorkbenchStore } from '../state/workbench.js'
import OnDemandDetails from '../ui/OnDemandDetails.vue'
import { conditionText, dimensions } from './field-diagnostics.js'

const props=defineProps({row:{type:Object,required:true},scope:Object})
const store=useWorkbenchStore()
const progress=props.row.diagnostic_progress
const location=props.row.scope??props.scope??props.row
const target={
  region:location.region,delay:Number(location.delay),universe:location.universe,
  dataset_id:props.row.dataset_id,field_id:props.row.field_id??props.row.id,
  target_sha256:progress.target_sha256,requested:progress.missing.map(item=>item.key).join(','),
}
const plan=ref(null),busy=ref(false),error=ref(''),taskId=ref(''),uncertain=ref(false)
const controller=new AbortController()
const groups=computed(()=>dimensions.map(({key,name})=>({
  name,conditions:(plan.value?.missing||[]).filter(item=>item.dimension===key)
    .map(item=>conditionText(key,item.parameter))
})).filter(group=>group.conditions.length))
const canStart=computed(()=>plan.value?.missing.length>0 && store.credentials?.configured &&
  !busy.value && !error.value && !taskId.value)

onMounted(async()=>{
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
  if(!window.confirm('确认授权在 BRAIN 执行真实诊断回测？\n'+
      [target.region,'D'+target.delay,target.universe,target.dataset_id,target.field_id].join(' / ')+
      '\n只补测当前字段缺失的条件，最多 '+count+' 条表达式，占用 1 个共享槽位。'+
      '已测条件不重跑，原任务保留。不会调用研究模型或提交 Alpha。'))return
  busy.value=true
  try{
    const receipt=await startDiagnosticFill(target,plan.value)
    taskId.value=receipt.task_id
  }catch(e){
    error.value=e.message
    if(![400,401,403,409].includes(e.status)){
      uncertain.value=true
      taskId.value=plan.value.operation_id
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
