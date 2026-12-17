import test from 'node:test'
import assert from 'node:assert/strict'
import {buildScopePreview,buildScopeStart,stagesFor,retainAndPreview} from '../src/shared/api/profile-plans.js'
import {familyMembers,profileHistory} from '../src/shared/api/data-intelligence.js'

const scope={region:'USA',universe:'TOP3000',delay:1},id='2'.repeat(32),sha='b'.repeat(64)
const form={lead:'lead',executor:'executor',mode:'build_missing',maximum:100,maxCalls:3,maxTokens:99}
const targets={kind:'datasets',dataset_ids:['d1','d2']}

test('DP-01/06/07 target restrictions and partial scope acceptance are explicit',()=>{
  assert.deepEqual(stagesFor('family','build_missing'),['family_semantics','field_semantics'])
  assert.deepEqual(stagesFor('fields','reclassify'),[])
  assert.throws(()=>buildScopePreview(scope,form,id,targets))
  const selected=buildScopePreview(scope,{...form,stages:stagesFor('datasets','build_missing')},id,targets)
  assert.deepEqual(selected.target,targets)
  const preview={plan_id:id,plan_sha256:sha,status:'PARTIAL',mode:form.mode}
  assert.throws(()=>buildScopeStart(preview,selected,true))
  assert.throws(()=>buildScopeStart(preview,selected,false,true))
  const request=buildScopeStart(preview,selected,true,true)
  assert.equal(request.accept_partial,true)
  assert.equal(request.plan_sha256,sha)
  assert.equal(request.operation_id,request.profile_plan_id)
  assert.equal(request.target,undefined)
  assert.throws(()=>buildScopePreview(scope,{...form,mode:'rebuild_selected'},id))
  assert.throws(()=>buildScopePreview(scope,{...form,maximum:true},id))
})

test('DP-07 preview retains only requested partitions without dispatching a task',async()=>{
  const previous=globalThis.fetch,calls=[]
  globalThis.fetch=async(path,options)=>{
    calls.push([path,JSON.parse(options.body)])
    return Response.json(calls.length===1?{status:'PARTIAL',catalog_sha256:sha,scope}
      :{status:'PARTIAL',mode:form.mode,plan_id:id,plan_sha256:sha,catalog_sha256:sha,blockers:[],
        estimated_model_calls:101,planned_items:101,missing_partitions:['d2'],
        effective_budget:{max_model_calls:3,max_reported_tokens:99}})
  }
  try{
    const request=buildScopePreview(scope,{...form,stages:['field_semantics']},id,targets)
    const plan=await retainAndPreview(request,sha)
    assert.equal(plan.planned_items,101)
    assert.deepEqual(calls.map(c=>c[0]),['/api/catalog/pull','/api/intelligence/profile-plans'])
    assert.deepEqual(calls[0][1].target,targets)
    assert.deepEqual(calls[1][1],request)
  }finally{globalThis.fetch=previous}
})

test('DP-08/10 family pages and historical versions never substitute another digest',async()=>{
  const previous=globalThis.fetch
  globalThis.fetch=async()=>Response.json({family_id:sha,taxonomy_sha256:'a'.repeat(64),dataset_id:'d1',complete:true,items:[]})
  try{
    await assert.rejects(familyMembers(scope,'d1',sha,sha))
    await assert.rejects(profileHistory(scope,{dataset_id:'d1',kind:'field_semantics',entity_id:'f1'},{sha}))
  }finally{globalThis.fetch=previous}
})
