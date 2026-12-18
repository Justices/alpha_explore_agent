<script setup>
import { ElAlert, ElButton, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import {dimensions,countText} from '../../shared/catalog/field-diagnostics.js'
import '../../shared/catalog/field-diagnostics.css'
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
      <SelectField label="字段族" v-model="family" aria-required="true" @change="page=null;q=''"
        clearable value-on-clear="" placeholder="请选择" filterable>
        <ElOption v-for="f in structure.classified_profiles.field_families" :key="f.family_id" :value="f.family_id" :label="f.label + ' · ' + f.member_count" />
      </SelectField>
      <label>成员搜索<ElInput v-model="q" maxlength="200" @update:model-value="page=null" /></label>
      <ElButton type="primary" native-type="submit" :disabled="busy||!family">读取字段族</ElButton>
    </form>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <template v-if="page">
      <p>{{page.family.definition||page.family.label}} · {{page.family.member_count}} 个成员 · 变体 {{page.family.variant_count??'未知'}} · 未取样变体 {{page.family.unsampled_variants??'未知'}}</p>
      <p>代表字段 {{page.family.representative_ids?.join('、')||'未设置'}} · 族外对照 {{page.family.counterexample_ids?.join('、')||'无'}}</p>
      <p>公共语义 {{page.semantics.status}} {{page.semantics.reason}} · 代表样本推断</p>
      <p v-for="c in page.semantics.claims" :key="c.axis">{{c.axis}} · {{c.statement}}（{{c.limitations}}）</p>
      <ProfileEvidence :scope="scope" :target="{kind:'field_family_semantics',dataset_id:dataset,entity_id:page.family_id}"/>
      <OnDemandDetails label="核对族版本、纳入规则和成员变体"><pre class="detail">{{JSON.stringify(page.family,null,2)}}</pre></OnDemandDetails>
      <OnDemandDetails class="fd-family" label="六维观测可比性（全族）">
        <p>按全族唯一字段计数，搜索与翻页不改变分母。可比字段是已观测字段的子集，须具有一致的样本、窗口、单位和方法。</p>
        <div v-if="page.diagnostics?.dimensions" class="scroll" role="region" aria-label="字段族六维观测" tabindex="0">
          <table aria-label="全族六维观测可比性">
            <thead><tr><th scope="col">诊断维度</th><th scope="col">已观测 / 全族</th><th scope="col">未测</th><th scope="col">可比</th><th scope="col">已测但不可比</th></tr></thead>
            <tbody><tr v-for="dim in dimensions" :key="dim.key">
              <th scope="row">{{dim.name}}</th>
              <td>{{countText(page.diagnostics.dimensions[dim.key]?.observed)}} / {{countText(page.diagnostics.dimensions[dim.key]?.members)}}</td>
              <td v-for="measure in ['unmeasured','comparable','incomparable']" :key="measure">{{countText(page.diagnostics.dimensions[dim.key]?.[measure])}}</td>
            </tr></tbody>
          </table>
        </div>
        <p v-else>暂无全族观测统计。</p>
        <p class="muted">未合并不同字段的持仓计数。原始分布和相关性未知。</p>
      </OnDemandDetails>
      <p>匹配 {{page.total}} 个字段 · 第 {{page.page}} / {{page.total_pages}} 页</p>
      <div v-for="row in page.items" :key="row.id" class="notice">
        <strong>{{row.id}}</strong> · {{row.type}} · {{row.units||'单位未知'}} · {{row.description||row.name}} · {{row.semantic_status}}
        <div>{{row.classification_tags.map(t=>t.axis+' / '+t.label).join(' · ')}}</div>
        <p v-for="claim in row.semantic_claims" :key="claim.axis">{{claim.statement}} · {{claim.limitations}}</p>
      </div>
      <div class="actions"><ElButton :disabled="page.page===1" @click="load(page.page-1)">上一页成员</ElButton>
        <ElButton :disabled="page.page>=page.total_pages" @click="load(page.page+1)">下一页成员</ElButton></div>
    </template>
  </section>
</template>
