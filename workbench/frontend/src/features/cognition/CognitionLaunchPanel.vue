<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { buildCognitionRequest, cognitionModels, startCognitionTask } from '../../shared/api/intelligence.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import './cognition.css'

const props=defineProps({
  scope:{type:Object,required:true},
  target:{type:Object,required:true},
  workflow:{type:String,required:true},
  expected:{type:String,default:null}
})
const emit=defineEmits(['started','cancel'])
const store=useWorkbenchStore()
const models=ref([]),modelsLoading=ref(false),modelError=ref('')
const busy=ref(false),error=ref(''),attemptedSignature=ref('')
const operationId=crypto.randomUUID().replaceAll('-','')
const form=reactive({lead:'',executor:'',maximum:100,allowModelCall:false,
  includeFieldSemantics:false,includeSignalPatterns:false})
let modelController=null,modelGeneration=0
const targetLabel=computed(()=>props.target.dataset_id?'Dataset '+props.target.dataset_id:'Category '+props.target.category_id)
const workflowLabel=computed(()=>props.workflow==='data_cognition'?'数据认知':'研究认知')
const ready=computed(()=>{
  const ids=new Set(models.value.map(row=>row.id))
  return store.credentials?.configured===true&&!modelsLoading.value&&!busy.value&&
    Number.isSafeInteger(form.maximum)&&form.maximum>=1&&form.maximum<=100&&
    ids.has(form.lead)&&ids.has(form.executor)&&form.allowModelCall===true
})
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
onUnmounted(()=>{modelGeneration++;modelController?.abort()})
async function submit(){
  if(busy.value)return
  let request
  try{
    request=buildCognitionRequest({
      scope:props.scope,target:props.target,workflow:props.workflow,maximum:form.maximum,
      lead:form.lead,executor:form.executor,allowModelCall:form.allowModelCall,
      operationId,expected:props.expected,
      includeFieldSemantics:form.includeFieldSemantics,
      includeSignalPatterns:form.includeSignalPatterns
    })
  }catch(e){error.value=e.message;return}
  const signature=JSON.stringify(request)
  if(attemptedSignature.value&&attemptedSignature.value!==signature){
    error.value='本次操作结果尚未核实，不能改变请求内容或更换操作标识。请先在任务监督器核对。'
    return
  }
  attemptedSignature.value=signature
  busy.value=true;error.value=''
  try{
    const result=await startCognitionTask(request)
    await store.refresh()
    emit('started',result)
  }catch(e){
    error.value=e.message+'。操作标识保持不变；如结果未知，先核对任务列表，再使用相同请求恢复，不要创建新的重复任务。'
    await store.refresh()
  }finally{busy.value=false}
}
</script>

<template>
  <StatePanel :title="workflowLabel+' · 独立任务授权'" :error="''" :loading="false" :empty="false">
    <p class="notice">目标 {{ targetLabel }} · 范围 {{ scope.region }} / D{{ scope.delay }} / {{ scope.universe }}。认知任务使用 0 个 Simulation 槽位；仅在下方明确授权后调用模型，发布结果仍是待验证知识，不是 Alpha 回测或资格证据。</p>
    <p v-if="!store.credentials?.configured" class="notice warn-text">需要已配置的 BRAIN 账号与平台目录权限。</p>
    <p v-if="modelsLoading" class="notice">正在读取可用模型注册项…</p>
    <p v-if="modelError" class="notice error" role="alert">{{ modelError }}</p>
    <form class="form-grid cognition-form" @submit.prevent="submit">
      <label>Lead 模型
        <select v-model="form.lead" required :disabled="busy||Boolean(attemptedSignature)||modelsLoading">
          <option value="">请选择已注册模型</option>
          <option v-for="model in models" :key="model.id" :value="model.id">{{ model.id }} · {{ model.kind }} / {{ model.provider }}</option>
        </select>
      </label>
      <label>Executor 模型
        <select v-model="form.executor" required :disabled="busy||Boolean(attemptedSignature)||modelsLoading">
          <option value="">请选择已注册模型</option>
          <option v-for="model in models" :key="model.id" :value="model.id">{{ model.id }} · {{ model.kind }} / {{ model.provider }}</option>
        </select>
      </label>
      <label>语义样本上限（1–100）
        <input v-model.number="form.maximum" type="number" min="1" max="100" step="1" required :disabled="busy||Boolean(attemptedSignature)" />
      </label>
      <label v-if="workflow==='data_cognition'&&target.dataset_id" class="check">
        <input v-model="form.includeFieldSemantics" type="checkbox" :disabled="busy||Boolean(attemptedSignature)" />
        对样本字段逐一分析语义（最多额外 100 次模型调用）
      </label>
      <label v-if="workflow==='research_cognition'" class="check">
        <input v-model="form.includeSignalPatterns" type="checkbox" :disabled="busy||Boolean(attemptedSignature)" />
        生成独立研究方法和信号模式建议（额外模型调用）
      </label>
      <label class="full check">
        <input v-model="form.allowModelCall" type="checkbox" required :disabled="busy||Boolean(attemptedSignature)" />
        我明确授权本次模型调用；不授权 Simulation、Alpha 提交或平台写操作
      </label>
      <p v-if="attemptedSignature" class="notice warn-text full">请求内容和 operation_id 已冻结。若提交结果未知，只能核对或重试完全相同的请求。</p>
      <p v-if="error" class="notice error full" role="alert">{{ error }}</p>
      <div class="actions full">
        <button type="submit" class="primary" :disabled="!ready&&!attemptedSignature || busy">{{ busy?'正在提交…':attemptedSignature?'使用原操作标识重试':'启动认知任务' }}</button>
        <button v-if="attemptedSignature" type="button" :disabled="busy" @click="store.refresh()">重新读取任务状态</button>
        <button type="button" :disabled="busy" @click="emit('cancel')">关闭</button>
      </div>
    </form>
  </StatePanel>
</template>
