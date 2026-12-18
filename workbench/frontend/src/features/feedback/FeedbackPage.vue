<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import { computed, onUnmounted, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { feedbackInbox, feedbackDecision, retryFeedbackPublication } from '../../shared/api/intelligence.js'
import {workflowLabel} from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './feedback.css'

const store=useWorkbenchStore()
const data=ref(null),loading=ref(false),submitting=ref(false),unknown=ref(false)
const error=ref(''),message=ref(''),notes=reactive({})
const cursor=ref(null),next=ref(null),page=ref(0)
let request=0
const available=computed(()=>store.credentials?.configured===true)
const actionableStatuses=new Set(['PENDING_REVIEW','NEEDS_EVIDENCE'])
const key=(source,item)=>source.task_id + ':' + item.sha256
function summary(source,item){
  return [item.proposal?.alpha_id || item.proposal?.field_ids?.[0] || workflowLabel(source),item.proposal?.kind || '反馈',
    item.publication?.status || '状态未知'].join(' · ')
}
function preview(item) {
  const raw=JSON.stringify(item?.proposal||{},null,2)
  return raw.length>12000 ? raw.slice(0,12000)+'\n…预览已截断，正式复核须核对原任务证据。' : raw
}
async function refresh(nextCursor=null,number=0){
  if(loading.value || submitting.value || !available.value)return
  const generation=++request
  loading.value=true;error.value='';message.value=''
  try{
    const value=await feedbackInbox(nextCursor)
    if(generation!==request)return
    data.value=value;cursor.value=nextCursor;next.value=value.next_cursor;page.value=number
    unknown.value=false
    for(const source of value.items)for(const item of source.items || []){
      const k=key(source,item)
      if(typeof notes[k]!=='string')notes[k]=item.publication?.review_note||''
    }
  }catch(e){if(generation===request){data.value=null;error.value=e.message}}
  finally{if(generation===request)loading.value=false}
}
async function decide(source,item,decision){
  if(!available.value || submitting.value || unknown.value)return
  if(!['accept','REJECTED','NEEDS_EVIDENCE'].includes(decision))return
  const note=(notes[key(source,item)]||'').trim()
  if(!note){error.value='复核依据不能为空';return}
  if(note.length>1200){error.value='复核依据不能超过 1200 字符';return}
  if(!window.confirm('确认对已核验来源的反馈作出 '+decision+' 决定？接受仅代表建议性知识发布，不证明预测效应。'))return
  submitting.value=true;error.value='';message.value=''
  try{
    const result=await feedbackDecision({source,item,decision,reviewNote:note})
    unknown.value=true
    message.value='服务端反馈回执 '+(result.status||'状态未知')+'；需重新读取原提议后才能继续操作。'
  }catch(e){unknown.value=true;error.value=e.message+'。操作结果可能不确定，请重新核对原反馈来源，避免重复提交。'}
  finally{submitting.value=false}
}
async function retry(source,phase){
  if(!available.value||submitting.value||unknown.value||!Object.hasOwn(source.retry||{},phase))return
  if(!window.confirm('按原冻结证据重试 '+phase+' 的反馈生成？如结果未知，不可猜测结果或重复生成。'))return
  submitting.value=true;error.value='';message.value=''
  try{
    const result=await retryFeedbackPublication({source,phase})
    unknown.value=true
    message.value='反馈重试回执 '+(result.status||'状态未知')+'。请重新读取提议与阶段状态。'
  }catch(e){unknown.value=true;error.value=e.message+'。请核对原回执再决定是否需要恢复。'}
  finally{submitting.value=false}
}
function nextPage(){if(next.value&&!loading.value)refresh(next.value,page.value+1)}
onUnmounted(()=>{request++})
</script>
<template>
  <StatePanel title="认知反馈待办与人工复核" :error="''" :empty="false">
    <p>只显示当前账号的反馈。接受后将发布为研究建议，不改变 Alpha 资格。</p>
    <p v-if="!available" class="notice warn-text">需先配置本地 BRAIN 凭证才能读取核验账号来源的反馈。</p>
    <div class="form-row">
      <ElButton :disabled="!available || loading || submitting" @click="refresh()">从首页重新扫描</ElButton>
      <ElButton :disabled="!available || loading || submitting || !data" @click="refresh(cursor,page)">核对当前扫描页</ElButton>
      <span>扫描页 {{ page+1 }} · {{ data?.consistency || '未开始' }}</span>
    </div>
    <p v-if="loading" class="notice">正在扫描原任务中的反馈与发布回执…</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="unknown" class="notice warn-text">上次写入已发出或结果未知。全部写操作锁定；必须重新读取当前状态后再人工判断，绝不能直接重发。</p>
    <template v-if="data">
      <p class="notice">本页任务扫描 {{ data.tasks_scanned ?? '未知' }} · 来源扫描 {{ data.sources_scanned ?? '未知' }} · 无法核验来源 {{ data.unavailable_sources ?? '未知' }}。</p>
      <p v-if="!data.items.length" class="notice">本页无待复核反馈；不代表其他任务或未来数据为空。</p>
      <article v-for="source in data.items" :key="source.task_id+':'+source.batch_ref" class="feedback-source">
        <h3>{{workflowLabel(source)}} · {{source.items?.length??0}} 项反馈</h3>
        <OnDemandDetails label="核对来源任务和批次">
          <p class="wrap">{{source.task_id}} · {{source.batch_ref}}</p>
        </OnDemandDetails>
        <OnDemandDetails v-for="item in source.items||[]" :key="item.sha256" class="feedback-proposal" :label="summary(source,item)">
          <p>Alpha {{ item.proposal?.alpha_id || '未绑定' }} · 字段 {{ item.proposal?.field_ids?.join('、') || '未声明' }}</p>
          <p v-if="item.proposal?.statement">{{item.proposal.statement}}</p>
          <OnDemandDetails label="核对反馈内容与证据">
            <p class="mono wrap">{{item.sha256}}</p><pre class="detail">{{ preview(item) }}</pre>
          </OnDemandDetails>
          <label class="feedback-note">复核依据（必填）
            <ElInput type="textarea" resize="vertical" v-model="notes[key(source,item)]" :rows="3" maxlength="1200" show-word-limit placeholder="注明核验依据与不确定性" />
          </label>
          <div class="form-row">
            <ElButton :disabled="submitting || unknown || !available" @click="decide(source,item,'accept')">接受为建议性知识</ElButton>
            <ElButton :disabled="submitting || unknown || !actionableStatuses.has(item.publication?.status)" @click="decide(source,item,'REJECTED')">拒绝</ElButton>
            <ElButton :disabled="submitting || unknown || !actionableStatuses.has(item.publication?.status)" @click="decide(source,item,'NEEDS_EVIDENCE')">待补证据</ElButton>
          </div>
        </OnDemandDetails>
        <div v-for="(receipt,phase) in source.retry||{}" :key="phase" class="feedback-retry">
          {{ phase }} · {{ receipt.status || 'RETRY_REQUIRED' }}
          <ElButton :disabled="submitting || unknown || !available" @click="retry(source,phase)">按冻结证据重试</ElButton>
        </div>
      </article>
      <div class="form-row">
        <ElButton :disabled="!next || loading || submitting" @click="nextPage">下一扫描页</ElButton>
        <span v-if="next">存在尚未扫描范围；翻页之间任务状态可能变化。</span>
      </div>
    </template>
    <p v-else-if="!loading" class="notice">点击“从首页重新扫描”才会检查本地反馈，不在页面加载时自动修改或消费研究证据。</p>
  </StatePanel>
</template>
