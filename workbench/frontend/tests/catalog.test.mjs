import test from 'node:test'
import assert from 'node:assert/strict'
import { regions, delays, universes, exactScope, changeScope } from '../src/shared/catalog/scope.js'
import { catalogDatasetPage, categoryStructure, fieldMemberPage } from '../src/shared/api/catalog.js'
const scopes=[{region:'USA',delay:0,universes:['TOP3000']},{region:'USA',delay:1,universes:['TOP1000','TOP3000']},{region:'CHN',delay:1,universes:['TOP2000']}]

test('field member page pins Dataset, family and evidence version',async()=>{
  const original=globalThis.fetch
  let requested=''
  globalThis.fetch=async url=>{
    requested=String(url)
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>({
      dataset_id:'analyst10',version:'a'.repeat(64),families:[],items:[{id:'eps'}],
      page:2,page_size:25,total:26,total_pages:2})}
  }
  try{
    const result=await fieldMemberPage({region:'USA',delay:1,universe:'TOP3000'},
      {datasetId:'analyst10',page:2,axis:'field_family',label:'EPS',version:'a'.repeat(64)})
    const query=new URLSearchParams(requested.split('?')[1])
    assert.equal(requested.split('?')[0],'/api/data-profiles/members')
    assert.equal(query.get('dataset_id'),'analyst10')
    assert.equal(query.get('axis'),'field_family')
    assert.equal(query.get('label'),'EPS')
    assert.equal(query.get('version'),'a'.repeat(64))
    assert.equal(result.items[0].id,'eps')
  }finally{globalThis.fetch=original}
})
test('platform options follow exact independent region delay universe scope',()=>{
  assert.deepEqual(regions(scopes),['CHN','USA'])
  assert.deepEqual(delays(scopes,'USA'),[0,1])
  assert.deepEqual(universes(scopes,'USA','0'),['TOP3000'])
  assert.equal(exactScope({region:'USA',delay:'0',universe:'TOP3000'},scopes),true)
  assert.equal(exactScope({region:'USA',delay:'0',universe:'TOP1000'},scopes),false)
})
test('changing Region or Delay invalidates stale Universe',()=>{
  assert.deepEqual(changeScope({region:'USA',delay:'1',universe:'TOP1000'},'region','CHN'),{region:'CHN',delay:'',universe:''})
  assert.deepEqual(changeScope({region:'USA',delay:'1',universe:'TOP1000'},'delay','0'),{region:'USA',delay:'0',universe:''})
})
test('Dataset pages support all eligible universes without transferring the full row list',async()=>{
  const original=globalThis.fetch
  let requested=''
  const body={
    complete:true,count_is_partial:false,categories:[],missing_universes:[],
    datasets:[{id:'analyst10',name:'Analyst Estimates'},{id:'fundamental6',name:'Fundamentals'}],
    items:[{id:'fundamental6',name:'Fundamentals',universes:['TOP3000']}],
    page:2,page_size:20,total:21,total_pages:2
  }
  globalThis.fetch=async url=>{
    requested=String(url)
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
  }
  try{
    const result=await catalogDatasetPage({region:'USA',delay:1,universe:''},{page:2,pageSize:20,q:'fundamental'})
    const query=new URLSearchParams(requested.split('?')[1])
    assert.equal(requested.split('?')[0],'/api/catalog/datasets')
    assert.equal(query.get('region'),'USA')
    assert.equal(query.get('delay'),'1')
    assert.equal(query.has('universe'),false)
    assert.equal(query.get('page'),'2')
    assert.equal(query.get('page_size'),'20')
    assert.equal(query.get('q'),'fundamental')
    assert.equal(result.items.length,1)
    assert.equal(result.datasets.length,2)
  }finally{globalThis.fetch=original}
})

test('Category summaries and Category Dataset membership both enforce server pagination',async()=>{
  const original=globalThis.fetch
  const responses=[
    {view:'categories',complete:true,categories:[],items:[{id:'cat1',name:'Category One',dataset_count:21}],
      page:1,page_size:20,total:1,total_pages:1},
    {view:'category_members',complete:true,categories:[],items:[{id:'cat1',datasets:[{id:'dataset21',name:'Dataset 21'}]}],
      page:2,page_size:20,total:21,total_pages:2}
  ]
  const requested=[]
  globalThis.fetch=async url=>{
    requested.push(String(url))
    const body=responses.shift()
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
  }
  try{
    const summary=await categoryStructure({region:'USA',delay:1,universe:'TOP3000'},{page:1,pageSize:20})
    assert.equal(summary.view,'categories')
    assert.equal(summary.items.length,1)
    const members=await categoryStructure({region:'USA',delay:1,universe:'TOP3000'},
      {category:'cat1',page:2,pageSize:20,q:'dataset21'})
    assert.equal(members.view,'category_members')
    assert.equal(members.items[0].datasets[0].id,'dataset21')
    assert.equal(new URLSearchParams(requested[1].split('?')[1]).get('page'),'2')
    assert.equal(new URLSearchParams(requested[1].split('?')[1]).get('category'),'cat1')
  }finally{globalThis.fetch=original}
})
