import test from 'node:test'
import assert from 'node:assert/strict'
import { regions, delays, universes, exactScope, changeScope } from '../src/shared/catalog/scope.js'
import { catalogDatasetPage } from '../src/shared/api/catalog.js'
const scopes=[{region:'USA',delay:0,universes:['TOP3000']},{region:'USA',delay:1,universes:['TOP1000','TOP3000']},{region:'CHN',delay:1,universes:['TOP2000']}]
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
    complete:true,count_is_partial:false,categories:[],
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
