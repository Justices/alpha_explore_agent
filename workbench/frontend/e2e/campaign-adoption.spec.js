import {choose} from './controls.js'
import {mockPage,mockDatasetPage} from './mock-pages.js'
import { test, expect } from '@playwright/test'

test('historical Regular Campaign without Task ID can be adopted with explicit registered models and slots',async({page})=>{
  const writes=[]
  const campaign={campaign_id:'campaign-adopt-1',status:'exited',resumable:true,contract_compatible:true,
    batches_completed:2,batches_attempted:3,coverage:{completed_combinations:2,eligible_combinations:5},
    budget:{used:{batches:3},limits:{batches:8}}}
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      let body={}
      if(path==='/api/status')body={campaigns:[campaign]}
      else if(path==='/api/campaigns')body={items:[campaign]}
      else if(path==='/api/tasks')body={items:[],scheduler:{reserved:0,limit:8,effective_available:8},platform:{pending:0}}
      else if(path==='/api/runtime-history')body=mockPage([],url.searchParams)
      else if(path==='/api/launch')body={status:'idle'}
      else if(path==='/api/launches')body={items:[],total:0,page:1,page_size:Number(new URL(request.url()).searchParams.get('page_size')||20),total_pages:1}
      else if(path==='/api/credentials')body={configured:true,authenticated:true}
      else if(path==='/api/models')body={entries:[
        {id:'lead-model',kind:'llm',provider:'deepseek'},
        {id:'executor-agent',kind:'agent',provider:'codex'}
      ]}
      else if(path==='/api/workbench-records')return route.fulfill({
        status:200,contentType:'application/json',headers:{ETag:'"'+ 'a'.repeat(64)+'"'},body:JSON.stringify({version:1,cases:[],alphas:[]})
      })
      if((path==='/api/tasks'||path==='/api/campaigns')&&Array.isArray(body.items)){
        const params=new URL(request.url()).searchParams
        const needle=(params.get('q')||'').toLowerCase()
        const rows=body.items.filter(row=>['task_id','campaign_id','status','workflow'].some(k=>String(row[k]||'').toLowerCase().includes(needle)))
        const size=Number(params.get('page_size')||20),total=rows.length,total_pages=Math.max(1,Math.ceil(total/size))
        const current=Math.min(Number(params.get('page')||1),total_pages)
        body={...body,items:rows.slice((current-1)*size,current*size),total,page:current,page_size:size,total_pages}
      }
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    if(request.method()==='POST'&&path==='/api/research'){
      const payload=request.postDataJSON();writes.push({path,payload})
      return route.fulfill({status:202,contentType:'application/json',body:JSON.stringify({status:payload.action==='adopt'?'ADOPT_ACCEPTED':'DELETED',task_id:'task-adopt-1'})})
    }
    writes.push({path,method:request.method()})
    return route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({error:'mock rejects unrelated writes'})})
  })
  page.on('dialog',dialog=>dialog.accept())
  await page.goto('/#/tasks/history')
  const row=page.locator('tr').filter({hasText:'campaign-adopt-1'})
  await expect(row.getByRole('button',{name:'接续历史研究'})).toBeVisible()
  await row.getByRole('button',{name:'接续历史研究'}).click()
  await choose(page,'接续 Lead','lead-model · llm / deepseek')
  await choose(page,'接续 Executor','executor-agent · agent / codex')
  await page.getByRole('region',{name:'历史 Campaign 接续设置'}).getByLabel('回测槽位（1–8）').fill('4')
  await page.getByRole('button',{name:'确认接续历史研究'}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/research',payload:{
    action:'adopt',id:'campaign-adopt-1',workflow:'regular',
    lead:'lead-model',executor:'executor-agent',simulation_slots:4
  }})
  await expect(page.locator('p.notice[role="status"]').filter({hasText:'ADOPT_ACCEPTED'})).toContainText('ADOPT_ACCEPTED')
})



test('unassigned historical Campaign evidence can be deleted without inventing a Task ID',async({page})=>{
  const writes=[]
  const campaign={campaign_id:'campaign-unassigned-1',status:'exited',resumable:false,contract_compatible:true,
    batches_completed:0,batches_attempted:0,coverage:{completed_combinations:0,eligible_combinations:0},
    budget:{used:{batches:0},limits:{batches:0}}}
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      let body={}
      if(path==='/api/status')body={campaigns:[campaign]}
      else if(path==='/api/campaigns')body={items:[campaign]}
      else if(path==='/api/tasks')body={items:[],scheduler:{reserved:0,limit:8,effective_available:8},platform:{pending:0}}
      else if(path==='/api/runtime-history')body=mockPage([],url.searchParams)
      else if(path==='/api/launch')body={status:'idle'}
      else if(path==='/api/launches')body={items:[],total:0,page:1,page_size:Number(new URL(request.url()).searchParams.get('page_size')||20),total_pages:1}
      else if(path==='/api/credentials')body={configured:true,authenticated:true}
      else if(path==='/api/workbench-records')return route.fulfill({
        status:200,contentType:'application/json',headers:{ETag:'"'+ 'a'.repeat(64)+'"'},body:JSON.stringify({version:1,cases:[],alphas:[]})
      })
      if((path==='/api/tasks'||path==='/api/campaigns')&&Array.isArray(body.items)){
        const params=new URL(request.url()).searchParams
        const needle=(params.get('q')||'').toLowerCase()
        const rows=body.items.filter(row=>['task_id','campaign_id','status','workflow'].some(k=>String(row[k]||'').toLowerCase().includes(needle)))
        const size=Number(params.get('page_size')||20),total=rows.length,total_pages=Math.max(1,Math.ceil(total/size))
        const current=Math.min(Number(params.get('page')||1),total_pages)
        body={...body,items:rows.slice((current-1)*size,current*size),total,page:current,page_size:size,total_pages}
      }
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    if(request.method()==='POST'&&path==='/api/research'){
      const payload=request.postDataJSON();writes.push({path,payload})
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({status:'DELETED'})})
    }
    writes.push({path,method:request.method()})
    return route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({error:'mock rejects unrelated writes'})})
  })
  page.on('dialog',async dialog=>{
    if(dialog.type()==='prompt')await dialog.accept('campaign-unassigned-1')
    else await dialog.accept()
  })
  await page.goto('/#/tasks/history')
  const row=page.locator('tr').filter({hasText:'campaign-unassigned-1'}).first()
  await expect(row.getByRole('button',{name:'删除研究'})).toBeVisible()
  await row.getByRole('button',{name:'删除研究'}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/research',payload:{
    action:'delete',id:'campaign-unassigned-1',task_id:null
  }})
  await expect(page.locator('p.notice[role="status"]').filter({hasText:'DELETED'})).toContainText('DELETED')
})
