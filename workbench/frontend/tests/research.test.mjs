import test from 'node:test'
import assert from 'node:assert/strict'
import { catalogDatasetPage } from '../src/shared/api/catalog.js'
import { readSummary, readCampaignDetail } from '../src/shared/api/research.js'

for(const complete of [true,false]){
  test('Regular reads merged membership and missing universes from one Dataset page, complete='+complete,async()=>{
    const original=globalThis.fetch
    const items=[{id:'analyst10',categories:['analyst'],universes:['TOP1000','TOP3000']}]
    const body={region:'USA',delay:1,universe:null,items,datasets:items,categories:[{id:'analyst'}],
      complete,count_is_partial:!complete,missing_universes:complete?[]:['TOP5000','TOP2000'],
      catalog_version:'c'.repeat(64),catalog_count:items.length,
      page:1,page_size:20,total_pages:1,total:1}
    const requests=[]
    globalThis.fetch=async url=>{
      requests.push(String(url))
      return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
    }
    try{
      const result=await catalogDatasetPage({region:'USA',delay:1},{category:'analyst'})
      assert.equal(requests.length,1)
      assert.equal(new URLSearchParams(requests[0].split('?')[1]).has('universe'),false)
      assert.deepEqual(result.items[0].universes,['TOP1000','TOP3000'])
      assert.equal(result.complete,complete)
      assert.deepEqual(result.missing_universes,complete?[]:['TOP5000','TOP2000'])
    }finally{globalThis.fetch=original}
  })
}

test('research summary reads bounded attempt pages and validates the response contract',async()=>{
  const original=globalThis.fetch
  let requested=''
  const body={campaign_id:'campaign-1',task_id:'task-1',dataset_reviews:[],
    dataset_reviews_page:{page:1,page_size:2,total:0,total_pages:1},research_attempts:[{attempt:5},{attempt:4}],
    research_attempts_page:{page:1,page_size:2,total:5,total_pages:3}}
  globalThis.fetch=async url=>{
    requested=String(url)
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
  }
  try{
    const result=await readSummary('campaign-1','task-1',{page:1,pageSize:2})
    const query=new URLSearchParams(requested.split('?')[1])
    assert.equal(query.get('id'),'campaign-1')
    assert.equal(query.get('task_id'),'task-1')
    assert.equal(query.get('page'),'1')
    assert.equal(query.get('page_size'),'2')
    assert.equal(result.research_attempts.length,2)
  }finally{globalThis.fetch=original}
})

test('research summary rejects a mismatched server page size',async()=>{
  const original=globalThis.fetch
  globalThis.fetch=async()=>({
    ok:true,status:200,headers:{get:()=> 'application/json'},
    json:async()=>({campaign_id:'campaign-1',task_id:'task-1',research_attempts:[],research_attempts_page:{page:1,page_size:99,total:0,total_pages:1}})
  })
  try{await assert.rejects(()=>readSummary('campaign-1','task-1',{page:1,pageSize:20}),/分页契约/)}
  finally{globalThis.fetch=original}
})

test('Campaign detail API requests a bounded view and validates response identity',async()=>{
  const original=globalThis.fetch
  let requested=''
  const body={campaign_id:'campaign-1',task_id:'task-1',view:'subtasks',
    items:[{dataset_id:'dataset-3'},{dataset_id:'dataset-4'}],page:2,page_size:2,total:5,total_pages:3}
  globalThis.fetch=async url=>{
    requested=String(url)
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
  }
  try{
    const result=await readCampaignDetail('campaign-1','task-1',{view:'subtasks',page:2,pageSize:2})
    const query=new URLSearchParams(requested.split('?')[1])
    assert.equal(query.get('id'),'campaign-1')
    assert.equal(query.get('task_id'),'task-1')
    assert.equal(query.get('view'),'subtasks')
    assert.equal(query.get('page'),'2')
    assert.equal(query.get('page_size'),'2')
    assert.deepEqual(result.items.map(item=>item.dataset_id),['dataset-3','dataset-4'])
  }finally{globalThis.fetch=original}
})

test('Campaign detail API rejects a mismatched Campaign identity',async()=>{
  const original=globalThis.fetch
  globalThis.fetch=async()=>({
    ok:true,status:200,headers:{get:()=> 'application/json'},
    json:async()=>({campaign_id:'another-campaign',view:'subtasks',items:[],page:1,page_size:20,total:0,total_pages:1})
  })
  try{await assert.rejects(()=>readCampaignDetail('campaign-1','task-1'),/身份契约/)}
  finally{globalThis.fetch=original}
})
