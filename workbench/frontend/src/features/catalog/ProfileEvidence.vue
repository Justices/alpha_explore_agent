<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {ref,watch,onUnmounted} from 'vue'
import {profileHistory,reviseTaxonomy,taxonomyPredecessor} from '../../shared/api/data-intelligence.js'
const props=defineProps({scope:{type:Object,required:true},target:{type:Object,required:true}})
const result=ref(null),detail=ref(null),view=ref('versions'),error=ref(''),busy=ref(false)
const impact=ref(null),reason=ref(''),rules=ref(''),reviews=ref('[]'),notice=ref('')
const emit=defineEmits(['published'])
let controller,generation=0
function reset(){
  generation++;controller?.abort();result.value=null;detail.value=null;busy.value=false
  impact.value=null;reason.value='';reviews.value='[]';rules.value='';error.value='';notice.value=''
}
watch(()=>JSON.stringify([props.scope,props.target]),reset)
watch([rules,reviews,reason],()=>{impact.value=null})
onUnmounted(reset)
async function load(nextView,offset=0,selected=null){
  const sha=selected?.proposed||selected?.sha256
  const gen=++generation
  controller?.abort();controller=new AbortController()
  busy.value=true;error.value='';notice.value='';detail.value=null;impact.value=null
  try{
    const data=await profileHistory(props.scope,props.target,{signal:controller.signal,view:nextView,offset,sha})
    if(gen!==generation)return
    if(sha){
      const publicationNo=selected.publication_no??data.publication_no
      const current=nextView==='versions' && sha===result.value.current && selected.current!==false &&
        (result.value.current_publication_no==null || publicationNo===result.value.current_publication_no)
      detail.value={...data,publication_no:publicationNo,current}
      rules.value=JSON.stringify(data.record.body.specification||{},null,2)
      reviews.value='[]';reason.value=''
    }else{result.value=data;view.value=nextView}
  }catch(e){if(gen===generation&&e.name!=='AbortError')error.value=e.message}
  finally{if(gen===generation)busy.value=false}
}
async function revise(publish){
  if(busy.value||!detail.value?.current||!reason.value.trim())return
  const gen=++generation
  busy.value=true;error.value=''
  try{
    const expected=taxonomyPredecessor(detail.value.sha256,detail.value.publication_no)
    const data=await reviseTaxonomy(props.scope,props.target,expected,JSON.parse(rules.value),
      JSON.parse(reviews.value),reason.value.trim(),publish?impact.value.impact_sha256:null)
    if(gen!==generation)return
    if(publish){
      reset();notice.value='已发布修订 '+data.sha256+'，请重新读取当前分类。';emit('published')
    }else impact.value=data
  }catch(e){if(gen===generation){impact.value=null;error.value=e.message}}
  finally{if(gen===generation)busy.value=false}
}
</script>
<template>
  <OnDemandDetails class="profile-evidence" label="证据历史与冲突">
    <div class="actions">
      <ElButton :disabled="busy" @click="load('versions')">读取版本</ElButton>
      <ElButton :disabled="busy" @click="load('conflicts')">查看冲突</ElButton>
    </div>
    <ElAlert v-if="error" :title="error" type="warning" :closable="false" show-icon />
    <p v-if="notice" role="status">{{notice}}</p>
    <template v-if="result">
      <p>{{view==='versions'?'历史版本':'发布冲突'}} {{result.total}} 条</p>
      <div v-for="row in result.items" :key="row.publication_no??row.sha256">
        <ElButton :disabled="busy||row.evidence_status!=='VERIFIED_HISTORICAL'" @click="load(view,0,row)">
          <span v-if="row.publication_no">第 {{ row.publication_no }} 次发布 · </span>
          {{row.current?'当前':''}} {{(row.proposed||row.sha256).slice(0,12)}} · {{row.producer||'冲突提案'}}
        </ElButton> {{row.evidence_status}}
        <p v-if="row.proposed">预期 {{row.expected||'无'}} · 冲突时 {{row.current_at_conflict}} · 当前 {{row.latest}}</p>
      </div>
      <ElButton v-if="result.next_offset!=null" :disabled="busy" @click="load(view,result.next_offset)">下一页历史</ElButton>
    </template>
    <template v-if="detail">
      <pre class="detail">{{JSON.stringify(detail.record,null,2)}}</pre>
      <fieldset v-if="target.kind.endsWith('_taxonomy')&&detail.current" :disabled="busy">
        <legend>抽查和修订当前规则</legend>
        <p v-if="detail.publication_no">当前发布序号 {{detail.publication_no}} · {{detail.sha256}}</p>
        <p>用原目录抽查分类。修订标签时同时维护词表，保留同一概念的 label_id。</p>
        <label>规则与词表 JSON<ElInput :disabled="busy" type="textarea" resize="vertical" :rows="10" v-model="rules" /></label>
        <label>抽查记录 JSON<ElInput :disabled="busy" type="textarea" resize="vertical" :rows="3" v-model="reviews" /></label>
        <p>每条记录填入 id、outcome 和 basis。结论可用 CORRECT、INCORRECT 或 UNKNOWN。</p>
        <label>修订原因<ElInput :disabled="busy" v-model="reason" maxlength="1000" /></label>
        <ElButton :disabled="busy||!reason.trim()" @click="revise(false)">预览修订影响</ElButton>
        <template v-if="impact">
          <p>归类变更 {{impact.changed}} 条 · 抽查准确率 {{impact.reviewed_accuracy==null?'未知':(impact.reviewed_accuracy*100).toFixed(1)+'%'}}</p>
          <pre class="detail">{{JSON.stringify(impact,null,2)}}</pre>
          <ElButton type="primary" :disabled="busy||!!impact.unsupported_rule_ids.length" @click="revise(true)">按预览发布修订</ElButton>
        </template>
      </fieldset>
    </template>
  </OnDemandDetails>
</template>
<style scoped>
.profile-evidence{overflow-wrap:anywhere;margin-block:.55rem}
fieldset{display:grid;gap:10px}
fieldset .el-button{justify-self:start}
fieldset :deep(.el-textarea__inner){font-family:ui-monospace,Consolas,monospace}
</style>
