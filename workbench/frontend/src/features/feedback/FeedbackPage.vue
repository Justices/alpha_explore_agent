<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import { computed, onUnmounted, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { feedbackInbox, feedbackDecision } from '../../shared/api/intelligence.js'
import {scopeLabel,workflowLabel} from '../../shared/ui/research-labels.js'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {confirmAction} from '../../shared/ui/confirm.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './feedback.css'

const store=useWorkbenchStore()
const data=ref(null),loading=ref(false),submitting=ref(false),unknown=ref(false)
const error=ref(''),message=ref(''),notes=reactive({})
const cursor=ref(null),next=ref(null),page=ref(0)
let request=0
const available=computed(()=>store.credentials?.configured===true)
const actionableStatuses=new Set(['PENDING_REVIEW','NEEDS_EVIDENCE'])
const key=(source,item)=>[source.source,source.task_id,source.batch_ref,source.result_id,item.sha256].join(':')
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
  if(!['accept','publish','REJECTED','NEEDS_EVIDENCE'].includes(decision))return
  const note=(notes[key(source,item)]||'').trim()
  if(!note){error.value='复核依据不能为空';return}
  if(note.length>1200){error.value='复核依据不能超过 1200 字符';return}
  const decisionLabel={accept:'接受',publish:'采纳并发布',REJECTED:'拒绝',NEEDS_EVIDENCE:'待补证据'}[decision]||decision
  const ok=await confirmAction({
    title:'确认反馈复核决定',
    message:decision==='publish'
      ?'发布后，后续同范围研究可引用这条建议。它不会改变 Alpha 资格。'
      :'确认对已核验来源的反馈作出“'+decisionLabel+'”决定？',
    details:[
      {label:'来源任务',value:source.task_id,mono:true},
      {label:'原批次',value:source.batch_ref,mono:true},
      {label:'提案摘要',value:item.sha256,mono:true},
      {label:'决定',value:decisionLabel},
      {label:'复核依据',value:note.length>120?note.slice(0,120)+'…':note}
    ],
    tone:decision==='REJECTED'?'warning':'primary',
    confirmText:'确认'+decisionLabel
  })
  if(!ok||!available.value||submitting.value||unknown.value)return
  submitting.value=true;error.value='';message.value=''
  try{
    const result=await feedbackDecision({source,item,decision,reviewNote:note})
    unknown.value=true
    message.value='服务端反馈回执 '+(result.status||'状态未知')+'。请重新读取原提案后再操作。'
  }catch(e){unknown.value=true;error.value=e.message+'。操作结果可能不确定，请重新核对原反馈来源，避免重复提交。'}
  finally{submitting.value=false}
}
function nextPage(){if(next.value&&!loading.value)refresh(next.value,page.value+1)}
onUnmounted(()=>{request++})
</script>
<template>
  <StatePanel title="认知反馈待办与人工复核" :error="''" :empty="false">
    <p>Regular 反馈按原批次复核。接受仅存档，选择发布后才可供后续研究参考。Super 与 Optimization 反馈按原结果复核。</p>
    <p v-if="!available" class="notice warn-text">需先配置本地 BRAIN 凭证才能读取核验账号来源的反馈。</p>
    <div class="form-row">
      <ElButton :disabled="!available || loading || submitting" @click="refresh()">从首页重新扫描</ElButton>
      <ElButton :disabled="!available || loading || submitting || !data" @click="refresh(cursor,page)">核对当前扫描页</ElButton>
      <span>{{data?'扫描页 '+(page+1):loading?'正在扫描':'未开始'}}</span>
    </div>
    <p v-if="loading" class="notice">正在扫描原任务中的反馈与发布回执…</p>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="unknown" class="notice warn-text">上次写入已发出或结果未知。全部写操作锁定；必须重新读取当前状态后再人工判断，绝不能直接重发。</p>
    <template v-if="data">
      <p class="notice">本页共 {{ data.items.length }} 条反馈，含已复核记录。</p>
      <p v-if="!data.items.length" class="notice">本页无待复核反馈；不代表其他任务或未来数据为空。</p>
      <article v-for="source in data.items" :key="source.task_id+':'+source.batch_ref+':'+source.items[0].sha256" class="feedback-source">
        <h3>{{workflowLabel(source)}} · {{source.items?.length??0}} 项反馈</h3>
        <OnDemandDetails label="核对来源任务和批次">
          <p class="wrap">{{source.task_id}} · {{source.batch_ref}}</p>
        </OnDemandDetails>
        <OnDemandDetails v-for="item in source.items||[]" :key="item.sha256" class="feedback-proposal" :label="summary(source,item)">
          <p>Alpha {{ item.proposal.alpha_id || '未绑定' }} · {{scopeLabel(item.proposal.scope)}}</p>
          <p v-if="source.source==='regular'">Dataset {{item.proposal.dataset_id}} · 字段 {{item.proposal.field_ids?.join('、')||'未声明'}}</p>
          <p v-else class="mono wrap">原结果 {{source.result_id}} · {{item.proposal.sample}} · {{item.proposal.observed_at}}</p>
          <p v-if="item.proposal.question">{{item.proposal.question}}</p>
          <p v-if="item.proposal.expression" class="mono wrap">{{item.proposal.expression}}</p>
          <OnDemandDetails label="核对反馈内容与证据">
            <p class="mono wrap">{{item.sha256}}</p><pre class="detail">{{ preview(item) }}</pre>
          </OnDemandDetails>
          <label class="feedback-note">复核依据（必填）
            <ElInput type="textarea" resize="vertical" v-model="notes[key(source,item)]" :rows="3" maxlength="1200" show-word-limit placeholder="注明核验依据与不确定性" />
          </label>
          <div class="form-row">
            <ElButton :disabled="submitting || unknown || !available || !actionableStatuses.has(item.publication.status)" @click="decide(source,item,'accept')">{{ source.source==='regular' ? '接受本条反馈' : '接受为建议性知识' }}</ElButton>
            <ElButton v-if="item.publication.can_publish" :disabled="submitting || unknown || !available" @click="decide(source,item,'publish')">采纳并发布为研究建议</ElButton>
            <ElButton :disabled="submitting || unknown || !available || !actionableStatuses.has(item.publication.status)" @click="decide(source,item,'REJECTED')">拒绝</ElButton>
            <ElButton :disabled="submitting || unknown || !available || !actionableStatuses.has(item.publication.status)" @click="decide(source,item,'NEEDS_EVIDENCE')">待补证据</ElButton>
          </div>
        </OnDemandDetails>
      </article>
      <div class="form-row">
        <ElButton :disabled="!next || loading || submitting" @click="nextPage">下一扫描页</ElButton>
        <span v-if="next">存在尚未扫描范围；翻页之间任务状态可能变化。</span>
      </div>
    </template>
    <p v-else-if="!loading" class="notice">点击“从首页重新扫描”才会检查本地反馈，不在页面加载时自动修改或消费研究证据。</p>
  </StatePanel>
</template>
