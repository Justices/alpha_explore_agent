import {postJson} from './http.js'

const digest=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value)
const operation=value=>typeof value==='string'&&/^[0-9a-f]{32}$/.test(value)

export const stageNames={
  dataset_taxonomy:'Dataset 经济分类',dataset_semantics:'独立 Dataset 语义',
  field_taxonomy:'全字段分类与归族',family_semantics:'字段族公共语义',field_semantics:'逐字段语义'
}
export const stagesFor=(kind,mode)=>{
  const offset={scope:0,category:0,datasets:1,family:3,fields:4}[kind]
  if(offset===undefined)return []
  return Object.keys(stageNames).slice(offset).filter(s=>mode!=='reclassify'||s.endsWith('_taxonomy'))
}
export function buildScopePreview(scope,form,operationId,target={kind:'scope'}){
  if(!operation(operationId)||!scope?.region||!scope?.universe||!['0','1'].includes(String(scope.delay)))
    throw new Error('请先选择完整的范围')
  if(!form.lead||!form.executor||!['build_missing','reclassify','rediscover','rebuild_selected'].includes(form.mode))
    throw new Error('请选择建设模式、Lead 和 Executor')
  if(![form.maximum,form.maxCalls,form.maxTokens].every(value=>Number.isSafeInteger(value)&&value>0)||form.maximum>100)
    throw new Error('请输入有效的样本数、调用次数和 token 预算')
  const reason=form.mode==='rebuild_selected'?form.reason?.trim():''
  if(form.mode==='rebuild_selected'&&(!reason||reason.length>1000))throw new Error('请填写重建原因')
  const stages=form.stages??['dataset_taxonomy']
  const allowed=stagesFor(target.kind,form.mode)
  if(!Array.isArray(stages)||!stages.length||stages.some(k=>!allowed.includes(k))||new Set(stages).size!==stages.length)
    throw new Error('请选择适用于当前目标和模式的建设内容')
  return {schema_version:1,operation_id:operationId,region:scope.region,delay:Number(scope.delay),
    universe:scope.universe,target,stages:[...stages],mode:form.mode,
    maximum:form.maximum,max_model_calls:form.maxCalls,max_reported_tokens:form.maxTokens,
    lead:form.lead,executor:form.executor,...(reason?{reason}:{})}
}

export async function retainAndPreview(request,catalogSha,signal){
  if(!digest(catalogSha))throw new Error('请重新读取完整 Dataset 目录')
  const {region,delay,universe}=request
  const {body:source}=await postJson('/api/catalog/pull',{
    kind:'profile_scope',region,delay,universe,snapshot_sha256:catalogSha,
    ...(request.stages.some(s=>['field_taxonomy','family_semantics','field_semantics'].includes(s))?{target:request.target}:{})
  },{signal})
  if(!['RETAINED','PARTIAL'].includes(source?.status)||source.catalog_sha256!==catalogSha||source.scope?.region!==region||
     source.scope?.delay!==delay||source.scope?.universe!==universe)
    throw new Error('归档版本与所选范围不一致，请重新读取目录')
  const {body}=await postJson('/api/intelligence/profile-plans',request,{signal})
  if(body?.plan_id!==request.operation_id||body.mode!==request.mode||
     !['READY','UNRESOLVED','PARTIAL'].includes(body.status)||!Array.isArray(body.blockers))
    throw new Error('建设计划响应与原请求不一致')
  if(body.status!=='UNRESOLVED'){
    const valid=n=>Number.isSafeInteger(n)&&n>=0
    if(body.catalog_sha256!==catalogSha||!digest(body.plan_sha256)||!valid(body.estimated_model_calls)||
        !valid(body.planned_items)||body.planned_items<1||!Array.isArray(body.missing_partitions)||
        (request.target.kind==='scope'&&body.dataset_count!==source.targets_total)||
        (body.status==='READY'&&(!valid(body.targets_total)||body.targets_total<1||
          body.estimated_model_calls>request.max_model_calls||body.blockers.length||body.missing_partitions.length))||
        ![body.effective_budget?.max_model_calls,body.effective_budget?.max_reported_tokens].every(n=>valid(n)&&n>0)||
        body.effective_budget.max_model_calls>request.max_model_calls||body.effective_budget.max_reported_tokens>request.max_reported_tokens)
      throw new Error('目录或预算已变化，请重新读取目录并预览')
  }
  return body
}

export function buildScopeStart(preview,request,authorized,acceptPartial=false){
  if(authorized!==true||!(preview?.status==='READY'||preview?.status==='PARTIAL'&&acceptPartial===true)||
     !operation(request.operation_id)||preview.plan_id!==request.operation_id||
     !digest(preview.plan_sha256)||preview.mode!==request.mode)
    throw new Error('请核对并授权已封存的建设计划')
  return {workflow:'data_cognition',profile_plan_id:preview.plan_id,plan_sha256:preview.plan_sha256,
    operation_id:request.operation_id,lead:request.lead,executor:request.executor,
    allow_model_call:true,accept_partial:preview.status==='PARTIAL'}
}
