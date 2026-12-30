import test from 'node:test'
import assert from 'node:assert/strict'
import { classificationGraph } from '../src/shared/api/data-intelligence.js'

const scope={region:'USA',delay:'0',universe:'TOP3000'}
test('graph query pins exactly one root, scope, page and evidence version',async t=>{
  const graph={root:'b'.repeat(64),version:'a'.repeat(64),nodes:[],edges:[],member_count:0,
    offset:12,next_offset:null,complete:true,omitted_classification_edges:0}
  const fetch=t.mock.method(globalThis,'fetch',async()=>Response.json(graph))
  const body=await classificationGraph(scope,{datasetId:'analyst10',axis:'information',offset:12,limit:12,version:'a'.repeat(64)})
  assert.deepEqual(body,graph)
  assert.equal(fetch.mock.callCount(),1)
  const [path,options]=fetch.mock.calls[0].arguments
  const url=new URL(path,'http://localhost')
  assert.equal(url.pathname,'/api/data-profiles/graph')
  assert.equal(options.method,'GET')
  assert.deepEqual(Object.fromEntries(url.searchParams),{
    region:'USA',delay:'0',universe:'TOP3000',dataset_id:'analyst10',
    axis:'information',offset:'12',limit:'12',version:'a'.repeat(64)
  })
})
test('graph query rejects ambiguous roots and invalid target identities',async()=>{
  await assert.rejects(classificationGraph(scope,{datasetId:'analyst10',categoryId:'analyst'}),/唯一/)
  await assert.rejects(classificationGraph(scope,{datasetId:'bad id'}),/标识/)
  await assert.rejects(classificationGraph(scope,{}),/唯一/)
})
test('graph query rejects invalid page bounds, axis and version pin',async()=>{
  await assert.rejects(classificationGraph(scope,{datasetId:'analyst10',offset:-1}),/分页/)
  await assert.rejects(classificationGraph(scope,{datasetId:'analyst10',limit:51}),/分页/)
  await assert.rejects(classificationGraph(scope,{datasetId:'analyst10',axis:'x'.repeat(121)}),/分类轴/)
  await assert.rejects(classificationGraph(scope,{datasetId:'analyst10',version:'bad'}),/版本/)
})
