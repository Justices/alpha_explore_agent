import {mockPage,mockDatasetPage} from './mock-pages.js'
import { test, expect } from '@playwright/test'

async function installCatalogApi(page,{extraDatasets=0}={}) {
  const reads=[],writes=[]
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      let body={}
      if(path==='/api/status')body={campaigns:[]}
      else if(path==='/api/campaigns')body={items:[]}
      else if(path==='/api/workbench-records')return route.fulfill({
        status:200,contentType:'application/json',headers:{ETag:'"'+ 'a'.repeat(64)+'"'},body:JSON.stringify({version:1,cases:[],alphas:[]})
      })
      else if(path==='/api/runtime-history')body=mockPage([],url.searchParams)
      else if(path==='/api/launch')body={status:'idle'}
      else if(path==='/api/launches')body={items:[],total:0,page:1,page_size:Number(new URL(request.url()).searchParams.get('page_size')||20),total_pages:1}
      else if(path==='/api/credentials')body={configured:true,authenticated:true}
      else if(path==='/api/tasks')body={items:[],scheduler:{reserved:0,limit:8,effective_available:8},platform:{pending:0}}
      else if(path==='/api/catalog/settings')body={source:'BRAIN',scopes:[
        {region:'USA',delay:1,universes:['TOP1000','TOP3000']}
      ]}
      else if(path==='/api/catalog/datasets'){
        const universe=url.searchParams.get('universe')
        reads.push({path,universe,refresh:url.searchParams.get('refresh')})
        const rows=universe==='TOP1000'
          ?[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000']}]
          :universe==='TOP3000'
            ?[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP3000']},
              {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]
            :[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000','TOP3000']},
              {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]
        for(let i=0;i<extraDatasets;i++)rows.push({id:'zz_dataset_'+String(i).padStart(2,'0'),name:'Long dataset description '.repeat(5),categories:['analyst'],universes:[universe||'TOP3000']})
        body={source:'BRAIN',complete:true,cache_status:'brain_api',observed_at:'2026-12-14T00:00:00Z',
          datasets:rows,categories:[{id:'analyst',name:'Analyst'},{id:'fundamental',name:'Fundamental'}],missing_universes:[]}
      }
      else if(path==='/api/models')body={entries:[
        {id:'deepseek-flash',kind:'llm',provider:'deepseek'},
        {id:'codex-cli',kind:'agent',provider:'codex'}
      ]}
      else if(path==='/api/slots')body={available:8}
      if((path==='/api/tasks'||path==='/api/campaigns')&&Array.isArray(body.items)){
        const params=new URL(request.url()).searchParams
        const needle=(params.get('q')||'').toLowerCase()
        const rows=body.items.filter(row=>['task_id','campaign_id','status','workflow'].some(k=>String(row[k]||'').toLowerCase().includes(needle)))
        const size=Number(params.get('page_size')||20),total=rows.length,total_pages=Math.max(1,Math.ceil(total/size))
        const current=Math.min(Number(params.get('page')||1),total_pages)
        body={...body,items:rows.slice((current-1)*size,current*size),total,page:current,page_size:size,total_pages}
      }
      if(path==='/api/catalog/datasets')body=mockDatasetPage(body,url.searchParams)
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    if(request.method()==='POST'&&path==='/api/catalog/pull'){
      const payload=request.postDataJSON();writes.push({path,payload})
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({status:'PREPARED',kind:payload.kind})})
    }
    writes.push({path,method:request.method()})
    return route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({error:'mock rejects unrelated writes'})})
  })
  return {reads,writes}
}

test('Regular launch refreshes all allowed Universes and restores Dataset selection and catalog preparation controls',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/research')
  await page.getByLabel(/Region/).selectOption('USA')
  await expect(page.getByText('analyst10 · Analyst estimates')).toBeVisible()
  await expect(page.getByText('fundamental20 · Fundamentals')).toBeVisible()

  const analyst=page.getByRole('checkbox',{name:/analyst10/})
  const fundamental=page.getByRole('checkbox',{name:/fundamental20/})
  await analyst.check()
  await page.getByRole('button',{name:'刷新 Dataset 目录'}).click()
  await expect.poll(()=>reads.filter(row=>row.refresh==='1').length).toBe(1)
  const refreshes=reads.filter(row=>row.refresh==='1')
  expect(refreshes[0].universe).toBeNull()
  await expect(analyst).toBeChecked()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(analyst).toBeChecked()
  await expect(fundamental).toBeChecked()
  await page.getByRole('button',{name:'清空选择'}).click()
  await expect(analyst).not.toBeChecked()
  await expect(fundamental).not.toBeChecked()

  await analyst.check()
  page.once('dialog',dialog=>dialog.accept())
  await page.getByRole('button',{name:'预先准备所选 Dataset 字段目录'}).click()
  await expect.poll(()=>writes.filter(row=>row.payload?.kind==='fields').length).toBe(2)
  expect(writes.filter(row=>row.payload?.kind==='fields').map(row=>row.payload)).toEqual([
    {kind:'fields',region:'USA',delay:1,universe:'TOP1000',dataset_ids:['analyst10']},
    {kind:'fields',region:'USA',delay:1,universe:'TOP3000',dataset_ids:['analyst10']}
  ])

  page.once('dialog',dialog=>dialog.accept())
  await page.getByRole('button',{name:'预先准备算子目录'}).click()
  await expect.poll(()=>writes.filter(row=>row.payload?.kind==='operators').length).toBe(1)
  expect(writes.at(-1).payload).toEqual({kind:'operators'})
})


test('Catalog page force-refreshes the exact selected Region / Delay / Universe partition',async({page})=>{
  const {reads}=await installCatalogApi(page)
  await page.goto('/#/catalog')
  await page.getByLabel('Region').selectOption('USA')
  await page.getByLabel('Delay').selectOption('1')
  await page.getByLabel('Universe').selectOption('TOP3000')
  await expect(page.getByText('analyst10 · Analyst estimates')).toBeVisible()
  await page.getByRole('button',{name:'刷新 Dataset 目录'}).click()
  await expect.poll(()=>reads.some(row=>row.universe==='TOP3000'&&row.refresh==='1')).toBe(true)
})

test('Field prestudy groups scope, Dataset pagination and field query without clipping',async({page})=>{
  const {reads,writes}=await installCatalogApi(page,{extraDatasets:43})
  await page.setViewportSize({width:1440,height:1000})
  await page.goto('/#/prestudy')
  const browser=page.locator('.prestudy-browser')
  await browser.getByLabel('Region',{exact:true}).selectOption('USA')
  await browser.getByLabel('Delay',{exact:true}).selectOption('1')
  await browser.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  const section=browser.getByRole('region',{name:'2. 选择 Dataset'})
  const field=browser.getByRole('region',{name:'3. 查询并选择字段'})
  await expect(section.getByText('共 45 条 · 第 1/3 页')).toBeVisible()
  await expect(section.getByText('目录来源：')).toBeVisible()
  await expect(field.getByRole('button',{name:'读取字段目录'})).toBeDisabled()
  await section.getByRole('button',{name:'下页'}).click()
  await expect(section.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await section.getByLabel('搜索 Dataset',{exact:true}).fill('analyst10')
  await expect(section.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await section.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(field.getByRole('button',{name:'读取字段目录'})).toBeEnabled()
  for(const width of [1440,768,390]){
    await page.setViewportSize({width,height:1000})
    await expect.poll(()=>browser.evaluate(node=>{
      const box=node.getBoundingClientRect()
      return [...node.querySelectorAll('input,select,button,time')].every(el=>{
        const rect=el.getBoundingClientRect()
        return rect.left>=box.left-1&&rect.right<=box.right+1
      })
    })).toBe(true)
  }
  expect(reads.some(row=>row.universe==='TOP3000')).toBe(true)
  expect(writes).toEqual([])
})
