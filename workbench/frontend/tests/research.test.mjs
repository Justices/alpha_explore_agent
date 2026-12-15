import test from 'node:test'
import assert from 'node:assert/strict'
import { mergePlatformDatasetCatalogs, readSummary, readCampaignDetail } from '../src/shared/api/research.js'

test('Regular dataset catalogs merge every allowed Universe without losing native membership',()=>{
  const merged=mergePlatformDatasetCatalogs([
    {universe:'TOP1000',data:{complete:true,cache_status:'brain_api',observed_at:'t1',
      missing_universes:[],categories:[{id:'analyst',name:'Analyst'}],
      datasets:[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000']},
        {id:'shared',name:'Shared',categories:['analyst'],universes:['TOP1000']}]}},
    {universe:'TOP3000',data:{complete:true,cache_status:'brain_api',observed_at:'t1',
      missing_universes:[],categories:[{id:'analyst',name:'Analyst'},{id:'fundamental',name:'Fundamental'}],
      datasets:[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP3000']},
        {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]}}
  ])
  assert.equal(merged.complete,true)
  assert.deepEqual(merged.datasets.find(row=>row.id==='analyst10').universes,['TOP1000','TOP3000'])
  assert.deepEqual(merged.datasets.map(row=>row.id).sort(),['analyst10','fundamental20','shared'])
  assert.deepEqual(merged.categories.map(row=>row.id).sort(),['analyst','fundamental'])
  assert.deepEqual(merged.universes,['TOP1000','TOP3000'])
  assert.equal(merged.cache_status,'brain_api')
  assert.equal(merged.observed_at,'t1')
})

test('an incomplete Universe keeps the aggregate catalog incomplete and reports the missing partition',()=>{
  const merged=mergePlatformDatasetCatalogs([
    {universe:'TOP1000',data:{complete:true,cache_status:'cache',missing_universes:[],categories:[],datasets:[]}},
    {universe:'TOP3000',data:{complete:false,cache_status:'cache',missing_universes:['TOP5000'],categories:[],datasets:[]}}
  ])
  assert.equal(merged.complete,false)
  assert.deepEqual(merged.missing_universes,['TOP5000','TOP3000'])
})

test('research summary reads bounded attempt pages and validates the response contract',async()=>{
  const original=globalThis.fetch
  let requested=''
  const body={research_attempts:[{attempt:5},{attempt:4}],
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
    json:async()=>({research_attempts:[],research_attempts_page:{page:1,page_size:99,total:0,total_pages:1}})
  })
  try{await assert.rejects(()=>readSummary('campaign-1','task-1',{page:1,pageSize:20}),/分页契约/)}
  finally{globalThis.fetch=original}
})

test('Campaign detail API returns only the requested paged view',async()=>{
  const original=globalThis.fetch
  let requested=''
  const body={campaign_id:'campaign-1',view:'subtasks',items:[{dataset_id:'dataset-2'}],
    page:2,page_size:20,total:21,total_pages:2}
  globalThis.fetch=async url=>{
    requested=String(url)
    return {ok:true,status:200,headers:{get:()=> 'application/json'},json:async()=>body}
  }
  try{
    const result=await readCampaignDetail('campaign-1','task-1',{view:'subtasks',page:2,pageSize:20})
    const query=new URLSearchParams(requested.split('?')[1])
    assert.equal(query.get('view'),'subtasks')
    assert.equal(query.get('page'),'2')
    assert.equal(query.get('page_size'),'20')
    assert.equal(result.items[0].dataset_id,'dataset-2')
  }finally{globalThis.fetch=original}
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
