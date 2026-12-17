<script setup>
import {ref,watch,onUnmounted} from 'vue'
import {familyMembers} from '../../shared/api/data-intelligence.js'
import ProfileEvidence from './ProfileEvidence.vue'
const props=defineProps({scope:Object,dataset:String,structure:Object})
const family=ref(''),q=ref(''),page=ref(null),busy=ref(false),error=ref('')
let controller,gen=0
function reset(){
  gen++;controller?.abort();family.value='';q.value='';page.value=null;error.value='';busy.value=false
}
watch(()=>[props.structure,props.dataset,props.scope],reset)
watch([family,q],()=>{gen++;controller?.abort();page.value=null;busy.value=false;error.value=''})
onUnmounted(reset)
async function load(number=1){
  const current=++gen
  controller?.abort();controller=new AbortController();busy.value=true;page.value=null;error.value=''
  try{
    const data=await familyMembers(props.scope,props.dataset,family.value,props.structure.taxonomy_sha256,
      {signal:controller.signal,page:number,q:q.value.trim()})
    if(gen===current)page.value=data
  }catch(e){if(gen===current&&e.name!=='AbortError')error.value=e.message}
  finally{if(gen===current)busy.value=false}
}
</script>
<template>
  <section v-if="structure?.classified_profiles?.field_families?.length">
    <h3>字段族与代表证据</h3>
    <form class="actions" @submit.prevent="load()">
      <label>字段族
        <select v-model="family" required @change="page=null;q=''">
          <option value="">请选择</option>
          <option v-for="f in structure.classified_profiles.field_families" :key="f.family_id" :value="f.family_id">{{f.label}} · {{f.member_count}}</option>
        </select>
      </label>
      <label>成员搜索<input v-model="q" maxlength="200" @input="page=null"/></label>
      <button :disabled="busy||!family">读取字段族</button>
    </form>
    <p v-if="error" class="notice error" role="alert">{{error}}</p>
    <template v-if="page">
      <p>{{page.family.definition||page.family.label}} · {{page.family.member_count}} 个成员 · 变体 {{page.family.variant_count??'未知'}} · 未取样变体 {{page.family.unsampled_variants??'未知'}}</p>
      <p>代表字段 {{page.family.representative_ids?.join('、')||'未设置'}} · 族外对照 {{page.family.counterexample_ids?.join('、')||'无'}}</p>
      <p>公共语义 {{page.semantics.status}} {{page.semantics.reason}} · 代表样本推断</p>
      <p v-for="c in page.semantics.claims" :key="c.axis">{{c.axis}} · {{c.statement}}（{{c.limitations}}）</p>
      <ProfileEvidence :scope="scope" :target="{kind:'field_family_semantics',dataset_id:dataset,entity_id:page.family_id}"/>
      <details><summary>核对族版本、纳入规则和成员变体</summary><pre class="detail">{{JSON.stringify(page.family,null,2)}}</pre></details>
      <details><summary>六维观测可比性（全族）</summary>
        <p v-for="(d,name) in page.diagnostics.dimensions" :key="name">{{name}} · 已观测 {{d.observed}} / {{d.members}} · 未测 {{d.unmeasured}} · 可比 {{d.comparable}} · 不可比 {{d.incomparable}}</p>
        <p>按成员计数，缺测量口径时仅列状态。原始分布和相关性未知。</p>
      </details>
      <p>匹配 {{page.total}} 个字段 · 第 {{page.page}} / {{page.total_pages}} 页</p>
      <div v-for="row in page.items" :key="row.id" class="notice">
        <strong>{{row.id}}</strong> · {{row.type}} · {{row.units||'单位未知'}} · {{row.description||row.name}} · {{row.semantic_status}}
        <div>{{row.classification_tags.map(t=>t.axis+' / '+t.label).join(' · ')}}</div>
        <p v-for="claim in row.semantic_claims" :key="claim.axis">{{claim.statement}} · {{claim.limitations}}</p>
      </div>
      <div class="actions"><button :disabled="page.page===1" @click="load(page.page-1)">上一页成员</button>
        <button :disabled="page.page>=page.total_pages" @click="load(page.page+1)">下一页成员</button></div>
    </template>
  </section>
</template>
