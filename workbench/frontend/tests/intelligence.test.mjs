import test from 'node:test'
import assert from 'node:assert/strict'
import { buildCognitionRequest } from '../src/shared/api/intelligence.js'

const scope={region:'USA',delay:'1',universe:'TOP3000'}
const base={scope,target:{dataset_id:'analyst10'},workflow:'data_cognition',
  maximum:100,lead:'deepseek-lead',executor:'codex-executor',
  allowModelCall:true,operationId:'a'.repeat(32)}

test('cognition request pins scope, target, roles, zero-simulation authorization and operation identity',()=>{
  assert.deepEqual(buildCognitionRequest(base),{
    workflow:'data_cognition',region:'USA',delay:1,universe:'TOP3000',dataset_id:'analyst10',
    maximum:100,lead:'deepseek-lead',executor:'codex-executor',allow_model_call:true,operation_id:'a'.repeat(32),
    include_field_semantics:false,include_dataset_semantics:false
  })
})
test('data cognition accepts Category targets but research cognition requires Dataset',()=>{
  assert.equal(buildCognitionRequest({...base,target:{category_id:'analyst'}}).category_id,'analyst')
  assert.throws(()=>buildCognitionRequest({...base,workflow:'research_cognition',target:{category_id:'analyst'}}),/Dataset/)
})
test('field semantics is limited to Dataset data cognition and signal patterns to research cognition',()=>{
  assert.equal(buildCognitionRequest({...base,includeFieldSemantics:true}).include_field_semantics,true)
  assert.equal(buildCognitionRequest({...base,includeDatasetSemantics:true}).include_dataset_semantics,true)
  assert.throws(()=>buildCognitionRequest({...base,target:{category_id:'analyst'},includeDatasetSemantics:true}),/Dataset/)
  assert.throws(()=>buildCognitionRequest({...base,target:{category_id:'analyst'},includeFieldSemantics:true}),/逐字段语义/)
  assert.equal(buildCognitionRequest({...base,workflow:'research_cognition',includeSignalPatterns:true}).include_signal_patterns,true)
  assert.throws(()=>buildCognitionRequest({...base,includeSignalPatterns:true}),/信号模式/)
})
test('model permission, sample bounds, operation id and expected version fail closed',()=>{
  assert.throws(()=>buildCognitionRequest({...base,allowModelCall:false}),/授权/)
  assert.throws(()=>buildCognitionRequest({...base,maximum:101}),/1–100/)
  assert.throws(()=>buildCognitionRequest({...base,operationId:'bad'}),/操作标识/)
  assert.throws(()=>buildCognitionRequest({...base,expected:'bad'}),/版本摘要/)
  assert.throws(()=>buildCognitionRequest({...base,workflow:'research_cognition',expected:'a'.repeat(64)}),/仅适用于数据认知/)
})


test('legacy optional flags are explicit false only for their supported target',()=>{
  const category=buildCognitionRequest({...base,target:{category_id:'analyst'}})
  assert.equal(Object.hasOwn(category,'include_field_semantics'),false)
  assert.equal(Object.hasOwn(category,'include_dataset_semantics'),false)
  const research=buildCognitionRequest({...base,workflow:'research_cognition'})
  assert.equal(research.include_signal_patterns,false)
  assert.equal(Object.hasOwn(research,'include_field_semantics'),false)
})
