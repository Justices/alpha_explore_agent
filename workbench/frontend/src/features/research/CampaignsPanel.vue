<script setup>
import { computed, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { issueResearchAction, readSummary } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'

const store=useWorkbenchStore()
const busy=ref(false),error=ref(''),message=ref(''),summary=ref(null),summaryId=ref('')
const campaigns=computed(()=>Array.isArray(store.agent?.campaigns)?store.agent.campaigns:[])
const active=new Set(['queued','running','recovering','execution_unknown'])
function campaignId(row){return row.campaign_id||row.id||''}
function taskFor(row){return (store.tasks?.items||[]).find(item=>item.task_id===row.task_id)||{}}
function modelSnapshot(row){return row.models||taskFor(row).models||{}}
function canResume(row){const m=modelSnapshot(row);return row.resumable===true&&row.contract_compatible!==false&&!!row.task_id&&!!campaignId(row)&&!!m.lead&&!!m.executor}
function canContinue(row){const m=modelSnapshot(row);return row.can_enable_continuation===true&&row.contract_compatible!==false&&!!row.task_id&&!!campaignId(row)&&!!m.lead&&!!m.executor}
function detail(row){return JSON.stringify({request:row.request,coverage:row.coverage,budget:row.budget,active_scope:row.active_scope,subtasks:row.subtasks,unresolved:row.unresolved,unselected_dataset_ids:row.unselected_dataset_ids},null,2)}
async function act(kind,row){
  if(busy.value||!row||!campaignId(row)||!row.task_id)return
  const models=modelSnapshot(row)
  if(['resume','continue'].includes(kind)&&(!models.lead||!models.executor)){error.value='缺少原任务 Lead / Executor 模型快照，禁止猜测模型续跑';return}
  if(kind==='resume'&&!canResume(row))return
  if(kind==='continue'&&!canContinue(row))return
  if(kind==='delete'&&active.has(row.status))return
  if(kind==='resume'&&!window.confirm('恢复原 Regular Campaign？沿用 Lead='+models.lead+'、Executor='+models.executor+'；未知 Simulation 不会自动重发。'))return
  if(kind==='continue'&&!window.confirm('在原 Regular Campaign 上启用持续研究？沿用原模型、范围和预算约束。'))return
  if(kind==='delete'&&window.prompt('永久删除该 Campaign 的本地日志、结果和恢复文件。输入完整 Campaign ID 确认：')!==campaignId(row))return
  const request=kind==='delete'
    ?{action:'delete',id:campaignId(row),task_id:row.task_id}
    :{action:'resume',id:campaignId(row),task_id:row.task_id,lead:models.lead,executor:models.executor,...(kind==='continue'?{continuous:true}:{})}
  busy.value=true;error.value='';message.value=''
  try{
    const result=await issueResearchAction(request)
    message.value='服务端已返回：'+(result.status||kind)+'；正在回读原任务状态。'
    await store.refresh()
  }catch(e){error.value=e.message+'。若结果不确定，请先回读任务状态，避免重复执行。'}
  finally{busy.value=false}
}
async function openSummary(row){
  if(busy.value||!row||!campaignId(row)||!row.task_id)return
  busy.value=true;error.value='';summary.value=null;summaryId.value=campaignId(row)
  try{summary.value=await readSummary(campaignId(row),row.task_id)}
  catch(e){error.value=e.message}
  finally{busy.value=false}
}
</script>
<template>
  <StatePanel title="Regular Campaign 管理 · 范围、预算与续跑" :error="store.errors.agent||''" :loading="store.loading&&!store.agent" :empty="!campaigns.length">
    <p class="notice">此处迁移旧版 Campaign 管理：显示用户硬约束、Dataset 子任务、覆盖率、预算与失败证据。恢复与持续研究沿用原任务模型快照；缺少快照时禁止猜测。删除只作用于本地研究证据，不会撤销已发送的平台请求。</p>
    <p v-if="!campaigns.length" class="notice">当前 Agent 状态没有 Regular Campaign 记录。</p>
    <div v-else class="scroll"><table>
      <thead><tr><th>Campaign</th><th>状态</th><th>批次完成 / 尝试</th><th>覆盖率</th><th>预算</th><th>操作</th></tr></thead>
      <tbody><tr v-for="row in campaigns" :key="campaignId(row)">
        <td class="mono">{{ campaignId(row) }}</td><td>{{ row.status||'未知' }} <span v-if="row.contract_compatible===false" class="tag warn">旧契约不可续跑</span></td>
        <td>{{ row.batches_completed??'未知' }} / {{ row.batches_attempted??'未知' }}</td>
        <td>{{ row.coverage?.completed_combinations??'未知' }} / {{ row.coverage?.eligible_combinations??'未知' }}</td>
        <td>{{ row.budget?.used?.batches??'未知' }} / {{ row.budget?.limits?.batches??'未设上限' }}</td>
        <td><div class="actions">
          <button v-if="row.has_summary" type="button" :disabled="busy" @click="openSummary(row)">查看复盘</button>
          <button v-if="canResume(row)" type="button" :disabled="busy" @click="act('resume',row)">恢复研究</button>
          <button v-if="canContinue(row)" type="button" :disabled="busy" @click="act('continue',row)">启用持续研究</button>
          <button v-if="!active.has(row.status)&&row.status!=='unreadable'&&row.task_id" type="button" :disabled="busy" @click="act('delete',row)">删除研究</button>
        </div></td>
      </tr><tr v-for="row in campaigns" :key="campaignId(row)+':detail'"><td colspan="6"><details><summary>范围、Dataset 子任务与失败历史 · {{ campaignId(row) }}</summary><pre class="detail">{{ detail(row) }}</pre></details></td></tr></tbody>
    </table></div>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <details v-if="summary" open><summary>研究复盘 · {{ summaryId }}</summary><pre class="detail">{{ JSON.stringify(summary,null,2) }}</pre></details>
  </StatePanel>
</template>
