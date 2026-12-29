<script setup>
import {onBeforeUnmount,ref} from 'vue'
import {ElAlert,ElButton} from 'element-plus'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {diagnosticPending,confirmedDiagnostic} from '../../shared/catalog/diagnostic-pending.js'
import {readPrestudyReceipt,issueFieldPrestudy} from '../../shared/api/prestudy.js'
import {reasonText,statusText} from '../../shared/catalog/field-diagnostics.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'

const pending=diagnosticPending(useWorkbenchStore())
const rows=ref([]), error=ref(''), busy=ref(false)
try { rows.value=pending.list() } catch(e){error.value=e.message}
const controller=new AbortController()
onBeforeUnmount(()=>controller.abort())

async function inspect(row,admit=false){
  if(busy.value)return
  if(admit && !(row.task?.can_continue===true &&
    window.confirm('沿用原确认的字段、预算和计划，仅登记这个尚未受理的补测目标？')))return
  busy.value=true;error.value=''
  try{
    if(admit)await issueFieldPrestudy({mode:'continue_admission',operation_id:row.operation_id,
      plan_sha256:row.plan_sha256,target_operation_ids:[row.task.operation_id],allow_brain_simulation:true})
    const receipt=await readPrestudyReceipt(row.operation_id,{signal:controller.signal})
    row.task=confirmedDiagnostic(row,receipt)
    row.plan_sha256=receipt.plan_sha256
    if(row.task.accepted && (row.task.task_id || row.task.deleted))pending.resolve(row.operation_id)
  }catch(e){row.task=null;if(!controller.signal.aborted)error.value=e.message}
  finally{busy.value=false}
}
</script>
<template>
  <StatePanel v-if="rows.length||error" title="补测待办">
    <ElAlert v-if="error" type="error" :title="error" :closable="false" show-icon/>
    <div v-for="row in rows" :key="row.operation_id" class="notice">
      <strong>{{row.target.dataset_id}} / {{row.target.field_id}}</strong> ·
      {{row.target.region}} · D{{row.target.delay}} · {{row.target.universe}}
      <ElButton :disabled="busy" @click="inspect(row)">核对补测回执</ElButton>
      <ElButton v-if="row.task && !row.task.accepted && !row.task.deleted && row.task.can_continue===true"
        :disabled="busy" @click="inspect(row,true)">继续受理原补测目标</ElButton>
      <RouterLink v-if="row.task?.task_id" :to="{name:'task-detail',params:{taskId:row.task.task_id}}">查看补测任务</RouterLink>
      <span v-else-if="row.task?.deleted">原任务已删除</span>
      <span v-else-if="row.task">尚未登记 · {{row.task.reason}}</span>
      <OnDemandDetails label="核对原确认内容">
        <pre class="detail">{{JSON.stringify(row.target,null,2)}}</pre>
        <p class="mono">原操作号 {{row.operation_id}}</p>
        <p v-for="item in row.task?.observations" :key="item.condition_sha">
          {{item.field_id}} · {{statusText(item.status)}} · {{reasonText(item.current_reason)}}
        </p>
      </OnDemandDetails>
    </div>
  </StatePanel>
</template>
