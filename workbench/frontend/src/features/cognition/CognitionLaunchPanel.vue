<script setup>
import { ElAlert, ElButton, ElCheckbox, ElCheckboxGroup, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import 'element-plus/es/components/checkbox-group/style/css'
import SelectField from '../../shared/ui/SelectField.vue'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { buildCognitionRequest, cognitionModels, startCognitionTask } from '../../shared/api/intelligence.js'
import { buildScopePreview, buildScopeStart, retainAndPreview, stageNames, stagesFor } from '../../shared/api/profile-plans.js'
import { readLaunchOperation } from '../../shared/api/research.js'
import {prepareFieldCatalog} from '../../shared/api/catalog.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './cognition.css'

const props=defineProps({
  scope:{type:Object,required:true},
  target:{type:Object,required:true},
  workflow:{type:String,required:true},
  expected:{type:String,default:null},
  catalogSha:{type:String,default:null},
  defaultFieldSemantics:{type:Boolean,default:false}
})
const emit=defineEmits(['started','cancel'])
const store=useWorkbenchStore()
const scopePlan=props.workflow==='data_cognition'&&Boolean(props.target.kind)
const preview=ref(null),previewRequest=ref(null)
let previewController=null
const blockers={
  CATALOG_NOT_PREPARED:'本地目录缺失或归档不可读，请重新读取目录',
  EMPTY_CATALOG:'当前目录没有 Dataset',
  TAXONOMY_UNAVAILABLE:'已有的分类版本或其原始目录无法核验',
  NO_RULES:'没有可用规则，请选择补缺或重新发现',
  SAMPLE_TOO_LARGE:'规则样本超过模型输入限制'
}
const actions={BUILD:'模型分析',REUSE:'复用',RECLASSIFY:'应用原规则',REBIND:'复核后沿用',UNKNOWN:'定义不足',MULTIPLE:'分项处理',UNAVAILABLE:'证据不可用'}
const targetNames={scope:'全范围',category:'指定 Category',datasets:'指定 Dataset',fields:'指定字段',family:'指定字段族'}
const models=ref([]),modelsLoading=ref(false),modelError=ref('')
const busy=ref(false),error=ref(''),attemptedSignature=ref(''),blockedByPending=ref(false)
const STORAGE_KEY='alpha-research-workbench.cognition-operation.v1'
const newOperationId=()=>crypto.randomUUID().replaceAll('-','')
function currentContext(){
  return {workflow:props.workflow,
    scope:{region:props.scope.region,delay:Number(props.scope.delay),universe:props.scope.universe},
    target:{...props.target},expected:props.expected||null}
}
function readPending(){
  try{
    const raw=sessionStorage.getItem(STORAGE_KEY)
    if(!raw)return null
    const value=JSON.parse(raw)
    if(!value||typeof value.operation_id!=='string'||!value.request||!value.context)return {invalid:true}
    return value
  }catch{return {invalid:true}}
}
const pending=readPending()
const lookup=ref(pending?.operation_id || ''), receipt=ref(null)
watch(lookup,()=>{receipt.value=null})
const samePending=Boolean(pending&&!pending.invalid&&JSON.stringify(pending.context)===JSON.stringify(currentContext()))
const operationId=ref(samePending?pending.operation_id:newOperationId())
if(pending&&!samePending)blockedByPending.value=true
const form=reactive({lead:'',executor:'',maximum:100,allowModelCall:false,
  stages:scopePlan?stagesFor(props.target.kind,'build_missing'):[],acceptPartial:false,
  mode:'build_missing',maxCalls:1,maxTokens:'',reason:'',
  includeFieldSemantics:props.workflow==='data_cognition'&&Boolean(props.target.dataset_id)&&props.defaultFieldSemantics,
  includeDatasetSemantics:props.workflow==='data_cognition'&&Boolean(props.target.dataset_id)&&props.defaultFieldSemantics,
  includeSignalPatterns:false})
if(samePending){
  form.lead=pending.request.lead||'';form.executor=pending.request.executor||''
  form.maximum=pending.previewRequest?.maximum??pending.request.maximum??100
  form.allowModelCall=pending.request.allow_model_call===true
  form.includeFieldSemantics=pending.request.include_field_semantics===true
  form.includeDatasetSemantics=pending.request.include_dataset_semantics===true
  form.includeSignalPatterns=pending.request.include_signal_patterns===true
  try{
    if(scopePlan){
      const saved=pending.previewRequest
      Object.assign(form,{stages:saved.stages,acceptPartial:pending.request.accept_partial,mode:saved.mode,maxCalls:saved.max_model_calls,
        maxTokens:saved.max_reported_tokens,reason:saved.reason||''})
      preview.value=pending.preview
      previewRequest.value=saved
    }
    const restored=currentRequest()
    if(JSON.stringify(restored)!==JSON.stringify(pending.request))throw new Error('pending request mismatch')
    attemptedSignature.value=JSON.stringify(restored)
  }catch{blockedByPending.value=true;attemptedSignature.value='';preview.value=null;previewRequest.value=null}
}
let modelController=null,modelGeneration=0
const targetLabel=computed(()=>scopePlan?targetNames[props.target.kind]:props.target.dataset_id?'Dataset '+props.target.dataset_id:'Category '+props.target.category_id)
const workflowLabel=computed(()=>props.workflow==='data_cognition'?'数据认知':'研究认知')
const ready=computed(()=>{
  const ids=new Set(models.value.map(row=>row.id))
  return store.credentials?.configured===true&&!modelsLoading.value&&!busy.value&&!blockedByPending.value&&
    Number.isSafeInteger(form.maximum)&&form.maximum>=1&&form.maximum<=100&&
    ids.has(form.lead)&&ids.has(form.executor)&&form.allowModelCall===true&&
    (!scopePlan||preview.value?.status==='READY'||preview.value?.status==='PARTIAL'&&form.acceptPartial)
})
function invalidatePreview(){
  previewController?.abort()
  preview.value=null;previewRequest.value=null;form.allowModelCall=false;form.acceptPartial=false
}
const permitted=computed(()=>stagesFor(props.target.kind,form.mode))
if(scopePlan)watch(()=>form.mode,()=>{
  if(!attemptedSignature.value)form.stages=form.stages.filter(s=>permitted.value.includes(s))
})
if(scopePlan)watch(()=>[form.mode,form.stages.join(','),form.maximum,form.lead,form.executor,form.maxCalls,form.maxTokens,form.reason,
  props.scope.region,props.scope.delay,props.scope.universe,props.catalogSha],()=>{
  if(!attemptedSignature.value)invalidatePreview()
},{flush:'sync'})
async function prepareMissing(){
  const ids=preview.value?.missing_partitions?.filter(id=>id!=='dataset_scope_catalog')
  if(!ids?.length||busy.value||attemptedSignature.value)return
  busy.value=true;error.value='';invalidatePreview()
  try{await prepareFieldCatalog(props.scope,ids)}
  catch(e){error.value=e.message}
  finally{busy.value=false}
}
async function planScope(){
  if(busy.value||attemptedSignature.value||blockedByPending.value)return
  invalidatePreview()
  error.value='';busy.value=true
  previewController=new AbortController()
  const {signal}=previewController
  try{
    operationId.value=newOperationId()
    const request=buildScopePreview(props.scope,form,operationId.value,props.target)
    const result=await retainAndPreview(request,props.catalogSha,signal)
    if(!signal.aborted){previewRequest.value=request;preview.value=result}
  }catch(e){if(!signal.aborted)error.value=e.message}
  finally{busy.value=false}
}
function currentRequest(){
  if(scopePlan){
    const request=buildScopePreview(props.scope,form,operationId.value,props.target)
    if(JSON.stringify(previewRequest.value)!==JSON.stringify(request))throw new Error('参数已变化，请重新预览')
    return buildScopeStart(preview.value,request,form.allowModelCall,form.acceptPartial)
  }
  return buildCognitionRequest({scope:props.scope,target:props.target,workflow:props.workflow,
    maximum:form.maximum,lead:form.lead,executor:form.executor,allowModelCall:form.allowModelCall,
    operationId:operationId.value,expected:props.expected,includeFieldSemantics:form.includeFieldSemantics,
    includeDatasetSemantics:form.includeDatasetSemantics,includeSignalPatterns:form.includeSignalPatterns})
}
async function loadModels(){
  const generation=++modelGeneration
  modelController?.abort();modelController=new AbortController()
  models.value=[];modelError.value=''
  if(!store.credentials?.configured)return
  modelsLoading.value=true
  try{
    const result=await cognitionModels({signal:modelController.signal})
    if(generation===modelGeneration)models.value=result
  }catch(e){if(generation===modelGeneration&&e.name!=='AbortError')modelError.value=e.message}
  finally{if(generation===modelGeneration)modelsLoading.value=false}
}
watch(()=>store.credentials?.configured,loadModels)
onMounted(loadModels)
onUnmounted(()=>{modelGeneration++;modelController?.abort();previewController?.abort()})
async function reconcilePending(){
  if(busy.value)return
  busy.value=true;error.value='';receipt.value=null
  try {
    const id=lookup.value.trim()
    const result=await readLaunchOperation(id)
    receipt.value=result
    if(result.accepted && readPending()?.operation_id===id){
      sessionStorage.removeItem(STORAGE_KEY)
      blockedByPending.value=false;attemptedSignature.value='';operationId.value=newOperationId()
      if(scopePlan)invalidatePreview()
    }
  }catch(e){error.value=e.message}
  finally{busy.value=false}
}
async function submit(){
  if(busy.value||blockedByPending.value)return
  let request
  try{
    request=currentRequest()
  }catch(e){error.value=e.message;return}
  const signature=JSON.stringify(request)
  const retry=Boolean(attemptedSignature.value)
  if(retry && (receipt.value?.operation_id!==operationId.value || receipt.value.accepted!==false)){
    error.value='请先按原操作号查询受理结果。';return
  }
  if(attemptedSignature.value&&attemptedSignature.value!==signature){
    error.value='本次操作结果尚未核实，不能改变请求内容或更换操作标识。请先在任务监督器核对。'
    return
  }
  try{
    const prior=readPending()
    if(prior&&(prior.operation_id!==operationId.value||JSON.stringify(prior.request)!==signature)){
      blockedByPending.value=true
      return
    }
    sessionStorage.setItem(STORAGE_KEY,JSON.stringify({context:currentContext(),operation_id:operationId.value,request,
      ...(scopePlan?{preview:preview.value,previewRequest:previewRequest.value}:{})}))
  }catch{
    error.value='浏览器无法保存本次 operation_id；为避免未知提交后重复创建，已阻止发送。'
    return
  }
  lookup.value=operationId.value;receipt.value=null
  attemptedSignature.value=signature
  busy.value=true;error.value=''
  try{
    const result=await startCognitionTask(request)
    if(scopePlan&&result.task_id!==operationId.value)throw new Error('任务标识与计划不一致')
    try{sessionStorage.removeItem(STORAGE_KEY)}catch{}
    try{await store.refresh()}catch{}
    emit('started',result)
  }catch(e){
    const rejected=[400,401,403,404,405,413,415,422].includes(e.status)||
      (scopePlan&&e.status===409&&e.code==='PROFILE_PLAN_CHANGED')
    if(rejected&&!retry){
      try{
        sessionStorage.removeItem(STORAGE_KEY)
        attemptedSignature.value=''
        operationId.value=newOperationId()
        if(scopePlan)invalidatePreview()
        error.value=e.message+'。服务端明确拒绝了请求，可以修正参数后重新提交。'
      }catch{
        error.value=e.message+'。无法清除原操作标记；请勿更换 operation_id。'
      }
    }else{
      error.value=e.message+'。操作标识保持不变；如结果未知，先核对任务列表，再使用相同请求恢复，不要创建新的重复任务。'
    }
    try{await store.refresh()}catch{}
  }finally{busy.value=false}
}
</script>

<template>
  <StatePanel :title="workflowLabel+' · 独立任务授权'" :error="''" :loading="false" :empty="false">
    <p class="notice">目标 {{ targetLabel }} · 范围 {{ scope.region }} / D{{ scope.delay }} / {{ scope.universe }}。认知任务使用 0 个 Simulation 槽位；仅在下方明确授权后调用模型，发布结果仍是待验证知识，不是 Alpha 回测或资格证据。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">需要已配置的 BRAIN 账号与平台目录权限。</p>
    <p v-if="blockedByPending" class="notice warn-text">检测到另一个目标存在尚未核实的认知任务提交。为避免重复创建，当前启动已阻断；请先在任务监督器回读原任务。</p>
    <p v-if="modelsLoading" class="notice">正在读取可用模型注册项…</p>
    <ElAlert v-if="modelError" type="error" :closable="false" show-icon :title="modelError" />
    <form class="form-grid cognition-form" @submit.prevent="submit">
      <SelectField label="Lead 模型" v-model="form.lead" aria-required="true"
        :disabled="busy||Boolean(attemptedSignature)||modelsLoading"
        clearable value-on-clear="" placeholder="请选择已注册模型" filterable>
        <ElOption v-for="model in models" :key="model.id" :value="model.id" :label="model.id + ' · ' + (model.kind || '未知') + ' / ' + (model.provider || '未知')" />
      </SelectField>
      <SelectField label="Executor 模型" v-model="form.executor" aria-required="true"
        :disabled="busy||Boolean(attemptedSignature)||modelsLoading"
        clearable value-on-clear="" placeholder="请选择已注册模型" filterable>
        <ElOption v-for="model in models" :key="model.id" :value="model.id" :label="model.id + ' · ' + (model.kind || '未知') + ' / ' + (model.provider || '未知')" />
      </SelectField>
      <label>{{scopePlan?'每包对象及规则样本上限（1–100）':'语义样本上限（1–100）'}}
        <ElInput v-model.number="form.maximum" type="number" min="1" max="100" step="1" required :disabled="busy||Boolean(attemptedSignature)" />
      </label>
      <template v-if="scopePlan">
        <SelectField label="建设模式" v-model="form.mode" :disabled="busy||!!attemptedSignature">
          <ElOption value="build_missing" label="补缺或复用当前分类" />
          <ElOption v-if="stagesFor(target.kind,'reclassify').length" value="reclassify" label="使用原规则重新分类" />
          <ElOption value="rediscover" label="重新发现规则" />
          <ElOption value="rebuild_selected" label="重建所选范围" />
        </SelectField>
        <label v-if="form.mode==='rebuild_selected'" class="full">重建原因
          <ElInput v-model="form.reason" required maxlength="1000" :disabled="busy||!!attemptedSignature" />
        </label>
        <label>模型调用预算
          <ElInput v-model.number="form.maxCalls" type="number" min="1" step="1" required :disabled="busy||!!attemptedSignature" />
        </label>
        <label>已报告 token 预算
          <ElInput v-model.number="form.maxTokens" type="number" min="1" step="1" required placeholder="请填写本次预算" :disabled="busy||!!attemptedSignature" />
        </label>
        <fieldset class="full" :disabled="busy||!!attemptedSignature">
          <legend>本次建设内容</legend>
          <ElCheckboxGroup v-model="form.stages" :disabled="busy||!!attemptedSignature" aria-label="本次建设内容">
            <ElCheckbox v-for="stage in permitted" :key="stage" :value="stage">{{stageNames[stage]}}</ElCheckbox>
          </ElCheckboxGroup>
          <OnDemandDetails label="核对所选目标"><pre class="detail">{{JSON.stringify(target,null,2)}}</pre></OnDemandDetails>
        </fieldset>
        <p class="notice full">每包最多 100 个对象，分包不限制总数。逐对象分析按实际缺口调用模型。token 用量在每次调用后核算。</p>
        <div class="actions full">
          <ElButton :disabled="busy||modelsLoading||!!attemptedSignature||blockedByPending||!form.lead||!form.executor"
            @click="planScope">归档当前目录并预览计划</ElButton>
        </div>
        <div v-if="preview" class="notice full" role="status">
          <p>计划 {{preview.plan_id}} · {{preview.status}} · Dataset {{preview.dataset_count??'未知'}} · 目标对象 {{preview.targets_total??'未知'}}</p>
          <template v-if="preview.status!=='UNRESOLVED'">
            <p>已知工作项 {{preview.planned_items}} · 分包 {{preview.pack_count}} · 可复用 {{preview.reusable_items}} · 尚需处理 {{preview.missing_items}}</p>
            <p v-if="preview.pending_family_partitions">还有 {{preview.pending_family_partitions}} 个分区的字段族待分类后确定。含这些族的模型调用上限为 {{preview.estimated_call_upper_bound}} 次。</p>
            <p v-if="preview.budget_pending" class="warn-text">按当前预算预计至少有 {{preview.budget_pending}} 次调用待后续计划处理。</p>
            <p>{{actions[preview.action]}} · 平台未归属 {{preview.uncategorized_count}} · 本次规则样本 {{preview.sample_count}} · 预计调用 {{preview.estimated_model_calls}} 次</p>
            <p>有效预算 {{preview.effective_budget.max_model_calls}} 次调用，{{preview.effective_budget.max_reported_tokens}} 个已报告 token</p>
            <p v-if="preview.coverage">已有标签 {{preview.coverage.classified}} / {{preview.coverage.total}} · 未分类 {{preview.coverage.unclassified}} · 分类冲突 {{preview.coverage.conflicting}}</p>
            <OnDemandDetails :label="'查看分区和版本影响' + (preview.impact_truncated?'（前 100 项）':'')">
              <pre class="detail">{{JSON.stringify(preview.members_by_partition,null,2)}}</pre>
              <p v-for="(row,i) in preview.impact" :key="i">第 {{row.pack}} 包 · {{stageNames[row.stage]}} · {{row.key.dataset_id||row.key.category_id||'范围'}} / {{row.key.entity_id}} · {{actions[row.action]}} · {{row.expected||'新建'}} {{row.reason}}</p>
            </OnDemandDetails>
            <OnDemandDetails label="核对计划与发布依据">
              <p class="mono">目录 {{preview.catalog_sha256}}</p>
              <p class="mono">原分类 {{preview.expected||'尚未发布'}}</p>
              <p class="mono">计划 {{preview.plan_sha256}}</p>
            </OnDemandDetails>
          </template>
          <p v-if="preview.missing_partitions?.length" class="warn-text">未读分区 {{preview.missing_partitions.join('、')}}
            <ElButton v-if="!preview.missing_partitions.includes('dataset_scope_catalog')" :disabled="busy||!!attemptedSignature" @click="prepareMissing">从平台准备这些字段目录，完成后请重新预览</ElButton>
          </p>
          <ElCheckbox v-if="preview.status==='PARTIAL'" v-model="form.acceptPartial" :disabled="busy||!!attemptedSignature">我接受本次部分覆盖和未处理范围</ElCheckbox>
          <p v-for="reason in preview.blockers" :key="reason" class="warn-text">{{blockers[reason]||reason}}</p>
        </div>
      </template>
      <ElCheckbox v-if="!scopePlan&&workflow==='data_cognition'&&target.dataset_id" v-model="form.includeFieldSemantics" :disabled="busy||Boolean(attemptedSignature)">对样本字段逐一分析语义（最多额外 100 次模型调用）</ElCheckbox>
      <ElCheckbox v-if="!scopePlan&&workflow==='data_cognition'&&target.dataset_id" v-model="form.includeDatasetSemantics" :disabled="busy||Boolean(attemptedSignature)">构建独立 Dataset 语义画像</ElCheckbox>
      <ElCheckbox v-if="workflow==='research_cognition'" v-model="form.includeSignalPatterns" :disabled="busy||Boolean(attemptedSignature)">生成独立研究方法和信号模式建议（额外 1 次模型调用）</ElCheckbox>
      <ElCheckbox v-if="!scopePlan||preview?.status==='READY'||preview?.status==='PARTIAL'&&form.acceptPartial" class="full" v-model="form.allowModelCall" aria-required="true" :disabled="busy||Boolean(attemptedSignature)">{{scopePlan?'我授权执行以上封存计划，仅在所示预算内调用模型':'我明确授权本次模型调用；不授权 Simulation、Alpha 提交或平台写操作'}}</ElCheckbox>
      <p v-if="attemptedSignature" class="notice warn-text full">待核对操作号 {{operationId}}。查询受理回执后可查看原任务。</p>
      <OnDemandDetails label="按原操作号查询受理结果">
        <label>原操作号<ElInput v-model="lookup" maxlength="32" placeholder="32 位操作号"/></label>
        <ElButton native-type="button" :disabled="busy || !lookup.trim()" @click="reconcilePending">查询受理回执</ElButton>
        <p v-if="receipt" role="status">{{receipt.accepted ? (receipt.deleted ? '原任务已受理并删除' : '已受理') : '尚未查到受理记录'}}</p>
        <RouterLink v-if="receipt?.task_id" :to="{name:'task-detail',params:{taskId:receipt.task_id}}">查看原任务</RouterLink>
      </OnDemandDetails>
      <ElAlert v-if="error" class="full" type="error" :closable="false" show-icon :title="error" />
      <div class="actions full">
        <ElButton native-type="submit" type="primary" :disabled="busy || (attemptedSignature ? receipt?.operation_id!==operationId || receipt?.accepted!==false : !ready)">{{ busy?'正在提交…':attemptedSignature?'使用原操作标识重试':'启动认知任务' }}</ElButton>
        <ElButton v-if="attemptedSignature" :disabled="busy" @click="store.refresh()">重新读取任务状态</ElButton>
        <ElButton :disabled="busy||Boolean(attemptedSignature)||blockedByPending" @click="emit('cancel')">关闭</ElButton>
      </div>
    </form>
  </StatePanel>
</template>
