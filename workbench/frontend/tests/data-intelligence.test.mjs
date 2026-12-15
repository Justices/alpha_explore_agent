import test from 'node:test'
import assert from 'node:assert/strict'
import { buildGraphQuery } from '../src/shared/api/data-intelligence.js'

const scope={region:'USA',delay:'0',universe:'TOP3000'}
test('graph query pins exactly one root, scope, page and evidence version',()=>{
  const query=buildGraphQuery(scope,{datasetId:'analyst10',axis:'information',offset:12,limit:12,version:'a'.repeat(64)})
  assert.deepEqual(Object.fromEntries(query.entries()),{
    region:'USA',delay:'0',universe:'TOP3000',dataset_id:'analyst10',
    axis:'information',offset:'12',limit:'12',version:'a'.repeat(64)
  })
})
test('graph query rejects ambiguous roots and invalid target identities',()=>{
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'analyst10',categoryId:'analyst'}),/唯一/)
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'bad id'}),/标识/)
  assert.throws(()=>buildGraphQuery(scope,{}),/唯一/)
})
test('graph query rejects invalid page bounds, axis and version pin',()=>{
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'analyst10',offset:-1}),/分页/)
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'analyst10',limit:51}),/分页/)
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'analyst10',axis:'x'.repeat(121)}),/分类轴/)
  assert.throws(()=>buildGraphQuery(scope,{datasetId:'analyst10',version:'bad'}),/版本/)
})
