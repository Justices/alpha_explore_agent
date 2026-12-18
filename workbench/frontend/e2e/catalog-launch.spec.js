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
        {region:'USA',delay:1,universes:['TOP1000','TOP3000']}, {region:'CHN',delay:1,universes:['TOP3000']}
      ]}
      else if(path==='/api/catalog/datasets'){
        const universe=url.searchParams.get('universe')
        const region=url.searchParams.get('region')
        reads.push({path,region,universe,refresh:url.searchParams.get('refresh')})
        const rows=region==='CHN'?[{id:'china_news',name:'China News',categories:['news'],universes:['TOP3000']}]:universe==='TOP1000'
          ?[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000']}]
          :universe==='TOP3000'
            ?[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP3000']},
              {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]
            :[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000','TOP3000']},
              {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]
        for(let i=0;i<extraDatasets;i++)rows.push({id:'zz_dataset_'+String(i).padStart(2,'0'),name:'Long dataset description '.repeat(5),categories:['analyst'],universes:[universe||'TOP3000']})
        const category=url.searchParams.get('category')
        reads.at(-1).category=category
        body={source:'BRAIN',region,delay:1,universe,complete:true,cache_status:'brain_api',observed_at:'2026-12-14T00:00:00Z',
          datasets:category?rows.filter(row=>row.categories.includes(category)):rows,categories:region==='CHN'?[{id:'news',name:'News'}]:[{id:'analyst',name:'Analyst'},{id:'fundamental',name:'Fundamental'}],missing_universes:[]}
      }
      else if(path==='/api/catalog/fields'){
        const dataset=url.searchParams.get('dataset_id'),q=url.searchParams.get('q')||''
        reads.push({path,dataset,q,cursor:url.searchParams.get('cursor'),coverage_min:url.searchParams.get('coverage_min'),alpha_count_max:url.searchParams.get('alpha_count_max'),filter_source:url.searchParams.get('filter_source'),theme:url.searchParams.get('theme'),refresh:url.searchParams.get('refresh')})
        const ids=dataset==='analyst10'?['estimate_earnings','estimate_revenue']:['book_value','cash_flow']
        const items=ids.map((id,index)=>({id,type:'MATRIX',description:id,prestudy_eligible:true,definition_sha256:'a'.repeat(64),alpha_count:index===0?1234:0,coverage:index===0?0.85:null,date_coverage:index===0?0.95:0,user_count:index===0?81:null,pyramid_multiplier:1.5,theme:false,themes:[],underutilized:false,date_created:'2026-07-01',dataset:{id:dataset,name:'Dataset fixture'},category:{id:'analyst',name:'Analyst'},subcategory:{id:'estimates',name:'Estimates'},region:'USA',delay:1,universe:'TOP3000'})).filter(row=>row.id.includes(q)&&(!url.searchParams.has('coverage_min')||(row.coverage!==null&&row.coverage>=Number(url.searchParams.get('coverage_min'))/100))&&(!url.searchParams.has('alpha_count_max')||row.alpha_count<=Number(url.searchParams.get('alpha_count_max'))))
        body={items,datasets:[{id:dataset}],complete:true,partition_count:1,completed_partitions:1,scan_mode:'sequential_dataset_partitions',next_cursor:null,partition_dataset_id:dataset,partition_total:items.length,prestudy_field_count:ids.length,observed_at:'2026-12-14T00:00:00Z',cache_status:'file_cache',snapshot_sha256:'b'.repeat(64),query_snapshot_sha256:'c'.repeat(64),...(url.searchParams.get('filter_source')==='platform'?{filter_source:'platform',filter_cache_status:'brain_api',filter_observed_at:'2026-12-17T00:00:00Z'}:{filter_source:'snapshot'})}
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
  await expect(page.getByText(/先选择地区/)).toBeVisible()
  await expect(page.locator('.dataset-list,.pagination-controls,.bulk-selection')).toHaveCount(0)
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
  await page.getByText('提前准备目录（可选）').click()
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
  await expect(field.getByRole('button',{name:'查询字段'})).toBeDisabled()
  await section.getByRole('button',{name:'下页'}).click()
  await expect(section.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await section.getByLabel('搜索 Dataset',{exact:true}).fill('analyst10')
  await expect(section.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await section.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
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

test('prestudy loads fields automatically and clears selection when Dataset or Category changes',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  const section=page.getByRole('region',{name:'2. 选择 Dataset'})
  const dataset=section.getByLabel('Dataset',{exact:true})
  const category=section.getByLabel('Category',{exact:true})
  await dataset.selectOption('analyst10')
  await page.getByRole('checkbox',{name:'选择字段 estimate_earnings'}).check()
  await expect(page.getByText('已选择 1 个明确字段 / 1 个 Dataset')).toBeVisible()
  await page.getByLabel('诊断表达式总预算（可选）').fill('6')
  await page.getByLabel('搜索字段',{exact:true}).fill('revenue')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_revenue'})).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toHaveCount(0)
  await expect(page.getByText('已选择 1 个明确字段 / 1 个 Dataset')).toBeVisible()
  await dataset.selectOption('fundamental20')
  await expect(page.getByRole('checkbox',{name:'选择字段 book_value'})).toBeVisible()
  await expect(page.getByLabel('搜索字段',{exact:true})).toHaveValue('')
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await expect(page.getByLabel('诊断表达式总预算（可选）')).toHaveValue('')
  await page.getByRole('checkbox',{name:'选择字段 book_value'}).check()
  await category.selectOption('analyst')
  await expect(section.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await expect(dataset).toHaveValue('')
  await expect(page.getByRole('checkbox',{name:'选择字段 book_value'})).toHaveCount(0)
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await dataset.selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).not.toBeChecked()
  expect(reads.some(row=>row.category==='analyst')).toBe(true)
  expect(reads.some(row=>row.dataset==='fundamental20')).toBe(true)
  expect(writes).toEqual([])
})

test('prestudy bulk selects eligible fields and clears them without submitting',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  const bulk=page.getByRole('group',{name:'批量选择'})
  await bulk.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeChecked()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_revenue'})).toBeChecked()
  await bulk.getByRole('button',{name:'取消当前页选择'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).not.toBeChecked()
  await bulk.getByRole('button',{name:'全选当前页'}).click()
  await bulk.getByRole('button',{name:'清空选择'}).click()
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  expect(writes).toEqual([])
})
test('Regular bulk selects matches across all server pages',async({page})=>{
  const {writes}=await installCatalogApi(page,{extraDatasets:43})
  await page.goto('/#/research')
  await page.getByLabel(/Region/).selectOption('USA')
  await expect(page.getByText('共 45 条 · 第 1/3 页')).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByText('已选择 45 个 Dataset（跨页保留选择）')).toBeVisible()
  await page.getByRole('button',{name:'下页'}).click()
  await expect(page.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await page.getByRole('button',{name:'取消当前页选择'}).click()
  await expect(page.getByText('已选择 25 个 Dataset（跨页保留选择）')).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy Region and Category constrain every Dataset query and invalidate prior selections',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  const browser=page.locator('.prestudy-browser')
  const region=browser.getByLabel('Region',{exact:true})
  const delay=browser.getByLabel('Delay',{exact:true})
  const universe=browser.getByLabel('Universe',{exact:true})
  const category=browser.getByLabel('Category',{exact:true})
  const dataset=browser.getByLabel('Dataset',{exact:true})
  await region.selectOption('USA')
  await delay.selectOption('1')
  await universe.selectOption('TOP3000')
  await category.selectOption('fundamental')
  await expect(dataset.locator('option[value="analyst10"]')).toHaveCount(0)
  await dataset.selectOption('fundamental20')
  await page.getByRole('checkbox',{name:'选择字段 book_value'}).check()
  await region.selectOption('CHN')
  await expect(dataset).toHaveValue('')
  await expect(page.getByRole('checkbox',{name:'选择字段 book_value'})).toHaveCount(0)
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await delay.selectOption('1')
  await universe.selectOption('TOP3000')
  await expect(category.locator('option[value="news"]')).toHaveCount(1)
  await expect(category.locator('option[value="fundamental"]')).toHaveCount(0)
  await category.selectOption('news')
  await expect(dataset.locator('option[value="china_news"]')).toHaveCount(1)
  await expect(dataset.locator('option[value="fundamental20"]')).toHaveCount(0)
  expect(reads.some(row=>row.region==='USA'&&row.category==='fundamental')).toBe(true)
  expect(reads.some(row=>row.region==='CHN'&&row.category==='news')).toBe(true)
  expect(writes).toEqual([])
})

test('prestudy shows snapshot Alpha count and coverage without confusing zero and unknown',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  const table=page.getByRole('region',{name:'字段元数据列表'})
  await expect(table.getByRole('columnheader',{name:'Alpha 数量'})).toBeVisible()
  const earnings=table.getByRole('row').filter({hasText:'estimate_earnings'})
  await expect(earnings.getByText('1,234',{exact:true})).toBeVisible()
  await expect(earnings.getByText('85.00%',{exact:true})).toBeVisible()
  await expect(earnings.getByText('95.00%',{exact:true})).toBeVisible()
  await expect(earnings.getByText('81',{exact:true})).toBeVisible()
  await expect(earnings.getByText('1.5×',{exact:true})).toBeVisible()
  await expect(earnings.getByText('2026-07-01',{exact:true})).toBeVisible()
  await expect(earnings.getByText('无',{exact:true})).toBeVisible()
  await expect(table.getByRole('columnheader',{name:'Date Created'})).toBeVisible()
  const revenue=table.getByRole('row').filter({hasText:'estimate_revenue'})
  await expect(revenue.getByRole('cell').nth(3)).toHaveText('0')
  await expect(revenue.getByRole('cell').nth(5)).toHaveText('未知')
  await expect(revenue.getByText('0.00%',{exact:true})).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy sends platform coverage and Alpha filters and uses them for all-results selection',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  await page.getByLabel('Instrument Coverage (%) 最小值',{exact:true}).fill('80')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_revenue'})).toHaveCount(0)
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeChecked()
  expect(reads.filter(row=>row.coverage_min==='80').length).toBeGreaterThanOrEqual(2)
  await page.getByRole('button',{name:'清空筛选'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_revenue'})).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy native platform filtering is explicit and preserves the query on bulk selection',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  await page.getByRole('checkbox',{name:'使用平台原生筛选（联网）'}).check()
  await page.getByRole('checkbox',{name:'Theme',exact:true}).check()
  await expect(page.getByRole('button',{name:'应用平台筛选'})).toBeEnabled()
  expect(reads.filter(r=>r.filter_source==='platform')).toHaveLength(0)
  await page.getByRole('button',{name:'应用平台筛选'}).click()
  await expect(page.getByText(/筛选来源：BRAIN 原生查询/)).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeChecked()
  expect(reads.filter(r=>r.filter_source==='platform'&&r.theme==='1').length).toBeGreaterThanOrEqual(2)
  expect(writes).toEqual([])
})

test('prestudy explicitly refreshes the selected field partition',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  expect(reads.filter(r=>r.path==='/api/catalog/fields'&&r.refresh==='1')).toHaveLength(0)
  await page.getByRole('button',{name:'刷新平台字段目录'}).click()
  await expect.poll(()=>reads.filter(r=>r.path==='/api/catalog/fields'&&r.refresh==='1'&&r.dataset==='analyst10').length).toBe(1)
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy shows shared capacity and submits the selected slots after explicit authorization',async({page})=>{
  await installCatalogApi(page)
  const posted=[]
  await page.route('**/api/field-prestudy',async route=>{
    posted.push(route.request().postDataJSON())
    return route.fulfill({status:202,json:{status:'ADMITTED',tasks:[{task_id:'prestudy'}]}})
  })
  await page.goto('/#/prestudy')
  await page.getByLabel('Region',{exact:true}).selectOption('USA')
  await page.getByLabel('Delay',{exact:true}).selectOption('1')
  await page.getByLabel('Universe',{exact:true}).selectOption('TOP3000')
  await page.getByRole('region',{name:'2. 选择 Dataset'}).getByLabel('Dataset',{exact:true}).selectOption('analyst10')
  await page.getByRole('checkbox',{name:'选择字段 estimate_earnings'}).check()
  await expect(page.getByText(/账户当前可用 8 \/ 8 槽/)).toBeVisible()
  const slots=page.getByLabel('每个 Dataset 的回测槽位')
  await expect(slots).toHaveValue('2')
  await slots.selectOption('3')
  const start=page.getByRole('button',{name:'明确授权并启动真实字段诊断'})
  page.once('dialog',dialog=>dialog.dismiss())
  await start.click()
  expect(posted).toEqual([])
  let confirmation
  page.once('dialog',async dialog=>{confirmation=dialog.message();await dialog.accept()})
  await start.click()
  await expect.poll(()=>posted.length).toBe(1)
  expect(confirmation).toContain('申请 3 个共享回测槽位')
  expect(posted[0].simulation_slots).toBe(3)
  expect(posted[0].allow_brain_simulation).toBe(true)
})
