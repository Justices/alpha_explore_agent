import {checkboxControl,checkOption,choose,chooseScope,dropdown,openOptions} from './controls.js'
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
      else if(path==='/api/credentials')body={pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true,authenticated:true,research_duplicate_guard:true,research_goal_criteria:true}
      else if(path==='/api/tasks')body={items:[],scheduler:{reserved:0,limit:8,effective_available:8},platform:{pending:0}}
      else if(path==='/api/catalog/settings')body={source:'BRAIN',native_field_filter:true,scopes:[
        {region:'USA',delay:1,universes:['TOP1000','TOP3000']}, {region:'CHN',delay:1,universes:['TOP3000']}
      ]}
      else if(path==='/api/catalog/datasets'){
        const universe=url.searchParams.get('universe')
        const region=url.searchParams.get('region')
        reads.push({path,region,universe,delay:url.searchParams.get('delay'),refresh:url.searchParams.get('refresh')})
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
        body={source:'BRAIN',region,delay:Number(url.searchParams.get('delay')),universe,complete:true,cache_status:'brain_api',observed_at:'2026-12-14T00:00:00Z',
          datasets:category?rows.filter(row=>row.categories.includes(category)):rows,categories:region==='CHN'?[{id:'news',name:'News'}]:[{id:'analyst',name:'Analyst'},{id:'fundamental',name:'Fundamental'}],missing_universes:[]}
      }
      else if(path==='/api/catalog/fields'){
        const dataset=url.searchParams.get('dataset_id'),q=url.searchParams.get('q')||''
        reads.push({path,dataset,q,cursor:url.searchParams.get('cursor'),coverage_min:url.searchParams.get('coverage_min'),alpha_count_max:url.searchParams.get('alpha_count_max'),filter_source:url.searchParams.get('filter_source'),theme:url.searchParams.get('theme'),refresh:url.searchParams.get('refresh')})
        const ids=dataset==='analyst10'?['estimate_earnings','estimate_revenue']:['book_value','cash_flow']
        const scope={region:url.searchParams.get('region'),delay:Number(url.searchParams.get('delay')),universe:url.searchParams.get('universe')}
        const items=ids.map((id,index)=>({id,type:'MATRIX',description:id,prestudy_eligible:true,definition_sha256:'a'.repeat(64),alpha_count:index===0?1234:0,coverage:index===0?0.85:null,date_coverage:index===0?0.95:0,user_count:index===0?81:null,pyramid_multiplier:1.5,theme:false,themes:[],underutilized:false,date_created:'2026-07-01',dataset:{id:dataset,name:'Dataset fixture'},category:{id:'analyst',name:'Analyst'},subcategory:{id:'estimates',name:'Estimates'},...scope,dataset_id:dataset})).filter(row=>row.id.includes(q)&&(!url.searchParams.has('coverage_min')||(row.coverage!==null&&row.coverage>=Number(url.searchParams.get('coverage_min'))/100))&&(!url.searchParams.has('alpha_count_max')||row.alpha_count<=Number(url.searchParams.get('alpha_count_max'))))
        body={scope,items,datasets:[{id:dataset}],complete:true,partition_count:1,completed_partitions:1,scan_mode:'sequential_dataset_partitions',next_cursor:null,partition_dataset_id:dataset,partition_total:items.length,prestudy_field_count:ids.length,observed_at:'2026-12-14T00:00:00Z',cache_status:'file_cache',snapshot_sha256:'b'.repeat(64),query_snapshot_sha256:'c'.repeat(64),...(url.searchParams.get('filter_source')==='platform'?{filter_source:'platform',filter_cache_status:'brain_api',filter_observed_at:'2026-12-17T00:00:00Z'}:{filter_source:'snapshot'})}
      }
      else if(path==='/api/models')body={entries:[
        {id:'deepseek-flash',kind:'llm',provider:'deepseek'},
        {id:'codex-cli',kind:'agent',provider:'codex'}
      ]}
      else if(path==='/api/slots')body={available:8,limit:8,capacity_valid:true,reconciled:true}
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
      const items=(payload.dataset_ids||[null]).map(dataset_id=>({dataset_id,count:2}))
      return route.fulfill({json:{source:'BRAIN',complete:true,items,count:items.length*2}})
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
  await choose(page,'Region','USA')
  await expect(page.getByText('analyst10 · Analyst estimates')).toBeVisible()
  await expect(page.getByText('fundamental20 · Fundamentals')).toBeVisible()

  const analyst=page.getByRole('checkbox',{name:/analyst10/})
  const fundamental=page.getByRole('checkbox',{name:/fundamental20/})
  await checkOption(analyst)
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

  await checkOption(analyst)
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
  await chooseScope(page,'USA','D1','TOP3000')
  await expect(page.getByText('analyst10 · Analyst estimates')).toBeVisible()
  await page.getByRole('button',{name:'刷新 Dataset 目录'}).click()
  await expect.poll(()=>reads.some(row=>row.universe==='TOP3000'&&row.refresh==='1')).toBe(true)
})

test('Field prestudy groups scope, Dataset pagination and field query without clipping',async({page})=>{
  const {reads,writes}=await installCatalogApi(page,{extraDatasets:43})
  await page.setViewportSize({width:1440,height:1000})
  await page.goto('/#/prestudy')
  const browser=page.locator('.prestudy-browser')
  await chooseScope(page,'USA','D1','TOP3000')
  const section=browser.getByRole('region',{name:'2. 选择 Dataset'})
  const field=browser.getByRole('region',{name:'3. 查询并选择字段'})
  await expect(section.getByText('共 45 条 · 第 1/3 页')).toBeVisible()
  await expect(section.getByText('目录来源：')).toBeVisible()
  await expect(field.getByRole('button',{name:'查询字段'})).toBeDisabled()
  await section.getByRole('button',{name:'下页'}).click()
  await expect(section.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await section.getByLabel('搜索 Dataset',{exact:true}).fill('analyst10')
  await expect(section.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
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
  await chooseScope(page,'USA','D1','TOP3000')
  const section=page.getByRole('region',{name:'2. 选择 Dataset'})
  await choose(page,'Dataset','analyst10 · Analyst estimates',section)
  await checkOption(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'}))
  await expect(page.getByText('已选择 1 个明确字段 / 1 个 Dataset')).toBeVisible()
  await page.getByLabel('诊断表达式总预算（可选）').fill('6')
  await page.getByLabel('搜索字段',{exact:true}).fill('revenue')
  await expect(checkboxControl(page,'选择字段 estimate_revenue')).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toHaveCount(0)
  await expect(page.getByText('已选择 1 个明确字段 / 1 个 Dataset')).toBeVisible()
  await choose(page,'Dataset','fundamental20 · Fundamentals',section)
  await expect(checkboxControl(page,'选择字段 book_value')).toBeVisible()
  await expect(page.getByLabel('搜索字段',{exact:true})).toHaveValue('')
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await expect(page.getByLabel('诊断表达式总预算（可选）')).toHaveValue('')
  await checkOption(page.getByRole('checkbox',{name:'选择字段 book_value'}))
  await choose(page,'Category','Analyst',section)
  await expect(section.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await expect(dropdown(page,'Dataset')).toContainText('选择待浏览 Dataset')
  await expect(page.getByRole('checkbox',{name:'选择字段 book_value'})).toHaveCount(0)
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await choose(page,'Dataset','analyst10 · Analyst estimates',section)
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).not.toBeChecked()
  expect(reads.some(row=>row.category==='analyst')).toBe(true)
  expect(reads.some(row=>row.dataset==='fundamental20')).toBe(true)
  expect(writes).toEqual([])
})

test('prestudy bulk selects eligible fields and clears them without submitting',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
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
  await choose(page,'Region','USA')
  await expect(page.getByText('共 45 条 · 第 1/3 页')).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByText('已选择 45 个 Dataset（跨页保留选择）')).toBeVisible()
  await page.getByRole('button',{name:'下页'}).click()
  await expect(page.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await page.getByRole('button',{name:'取消当前页选择'}).click()
  await expect(page.getByText('已选择 25 个 Dataset（跨页保留选择）')).toBeVisible()
  expect(writes).toEqual([])
})

async function finishResearchForm(page) {
  await page.getByLabel('研究目标',{exact:true}).fill('quality')
  await choose(page,'研究规划 Lead',/deepseek-flash/)
  await choose(page,'研究执行 Executor',/codex-cli/)
  return page.getByRole('button',{name:/启动研究/})
}

test('an older server cannot receive launches from the updated panel',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.route('**/api/credentials',route=>route.fulfill({json:{
    pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true}}))
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  await expect(await finishResearchForm(page)).toBeDisabled()
  await expect(page.getByText(/当前服务尚不支持跨页重复检查/)).toBeVisible()
  await expect(page.getByRole('switch',{name:'达标后自动停止'})).toBeDisabled()
  await expect(page.getByRole('button',{name:/范围预检/})).toBeEnabled()
  expect(writes).toEqual([])
})

test('a formal goal survives launch and stays out of the scope preview',async({page})=>{
  await installCatalogApi(page)
  const calls = []
  await page.route('**/api/plan',route=>{
    calls.push(route.request().postDataJSON())
    return route.fulfill({json:{region:'USA',delay:1}})
  })
  await page.route('**/api/launch',route=>{
    const data = route.request().postDataJSON()
    calls.push(data)
    return route.fulfill({status:202,json:{accepted:true,operation_id:data.operation_id,task_id:'d'.repeat(32)}})
  })
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  const submit = await finishResearchForm(page)
  await page.getByText('达标后自动停止',{exact:true}).click()
  await page.getByLabel('目标数量',{exact:true}).fill('2')
  await page.getByLabel('Margin 严格大于（bp）',{exact:true}).fill('10')
  page.on('dialog',dialog=>dialog.accept())
  await page.getByRole('button',{name:/范围预检/}).click()
  await expect.poll(()=>calls.length).toBe(1)
  expect(calls[0]).not.toHaveProperty('goal_criteria')
  await submit.click()
  await expect.poll(()=>calls.length).toBe(2)
  expect(calls[1].goal_criteria).toEqual({qualification:'CANDIDATE',count:2,margin_gt_bp:10})
})

test('a second tab links to the existing task and requires fresh consent for the newest match',async({page,context})=>{
  const second=await context.newPage()
  const posted=[],ids=['a','b','c'].map(c=>c.repeat(32))
  let current=null
  async function openForm(tab){
    await installCatalogApi(tab)
    await tab.route('**/api/launch',route=>{
      const payload=route.request().postDataJSON(),operation_id=payload.operation_id
      posted.push(payload)
      if(current && payload.confirm_duplicate_of!==current)
        return route.fulfill({status:409,json:{code:'DUPLICATE_RESEARCH',error:'已有相同参数的研究',
          operation_id,existing_task_id:current,accepted:false}})
      current=current ? ids[2] : ids[0]
      return route.fulfill({status:202,json:{accepted:true,operation_id,task_id:current,current:{status:'queued'}}})
    })
    await tab.goto('/#/research')
    await choose(tab,'Region','USA')
    return finishResearchForm(tab)
  }
  const firstSubmit=await openForm(page),submit=await openForm(second)
  page.once('dialog',d=>d.accept())
  await firstSubmit.click()
  await expect(page.getByRole('link',{name:'查看本次任务'})).toHaveAttribute('href','#/tasks/'+ids[0])
  second.once('dialog',d=>d.accept())
  await submit.click()
  const existing=second.getByRole('link',{name:'查看已有任务'})
  const again=second.getByRole('button',{name:'准备另建相同任务'})
  await expect(existing).toHaveAttribute('href','#/tasks/'+ids[0])
  await expect(second.getByText('已有相同参数的研究，本次未新建任务。')).toBeVisible()
  await expect(second.getByRole('link',{name:'查看本次任务'})).toHaveCount(0)
  await expect(submit).toBeDisabled()
  expect(posted[1].operation_id).not.toBe(posted[0].operation_id)
  expect(posted[1]).not.toHaveProperty('confirm_duplicate_of')
  await second.setViewportSize({width:375,height:812})
  expect(await second.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await again.click()
  second.once('dialog',d=>d.dismiss())
  await submit.click()
  await expect(submit).toBeDisabled()
  expect(posted).toHaveLength(2)
  await again.click()
  await second.getByLabel('研究目标',{exact:true}).fill('different')
  await expect(existing).toHaveCount(0)
  await second.getByLabel('研究目标',{exact:true}).fill('quality')
  await expect(again).toBeVisible()
  current=ids[1] // A third request won the race before the confirmation arrived.
  for(const target of ids.slice(0,2)){
    await expect(existing).toHaveAttribute('href','#/tasks/'+target)
    await expect(submit).toBeDisabled()
    await again.click()
    second.once('dialog',async d=>{
      expect(d.message()).toContain(target)
      expect(d.message()).toContain('再次使用预算')
      await d.accept()
    })
    await submit.click()
    await expect.poll(()=>posted.at(-1).confirm_duplicate_of).toBe(target)
  }
  await expect(second.getByRole('link',{name:'查看本次任务'})).toHaveAttribute('href','#/tasks/'+ids[2])
  await expect(existing).toHaveCount(0)
  await expect(submit).toBeDisabled()
  expect(new Set(posted.map(p=>p.operation_id)).size).toBe(4)
  expect(posted).toHaveLength(4)
})

test('Regular retains only the confirmed ID across pages, search and a delayed launch receipt',async({page})=>{
  await installCatalogApi(page,{extraDatasets:43})
  const requests=[],lookups=[]
  let accepted=false
  await page.route('**/api/launch',route=>{
    requests.push(route.request().postDataJSON())
    return route.fulfill({status:503,json:{code:'COMMIT_UNKNOWN',error:'提交结果未知'}})
  })
  await page.route('**/api/launch?operation_id=*',route=>{
    const operation_id=new URL(route.request().url()).searchParams.get('operation_id')
    lookups.push(operation_id)
    return route.fulfill({json:{operation_id,accepted,...(accepted?{task_id:'e'.repeat(32),
      initial_launch_id:'f'.repeat(32),request_kind:'run-campaign',current:{status:'queued'}}:{})}})
  })
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  await checkOption(page.getByRole('checkbox',{name:/analyst10/}))
  await page.getByRole('button',{name:'下页'}).click()
  await expect(page.getByText('共 45 条 · 第 2/3 页')).toBeVisible()
  await page.getByLabel('搜索 Dataset ID 或名称').fill('fundamental20')
  await expect(page.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await expect(page.getByText('已选择 1 个 Dataset（跨页保留选择）')).toBeVisible()
  const submit=await finishResearchForm(page)
  page.once('dialog',async dialog=>{
    expect(dialog.message()).toContain('仅研究以下 1 个 Dataset：analyst10')
    await dialog.accept()
  })
  await submit.click()
  await expect(page.getByText('提交结果未知',{exact:true})).toBeVisible()
  expect(requests).toHaveLength(1)
  expect(requests[0].dataset_ids).toEqual(['analyst10'])
  const id=requests[0].operation_id
  expect(lookups).toEqual([id])
  const lookup=page.getByRole('button',{name:'刷新本地状态并核对'})
  await lookup.click()
  await expect(page.getByText(/尚未查到原操作的受理结果/)).toBeVisible()
  await page.getByLabel('研究目标',{exact:true}).fill('edited')
  await expect(submit).toBeDisabled()
  await page.reload()
  await expect(page.getByText(/尚未查到原操作的受理结果/)).toBeVisible()
  await expect(lookup).toBeEnabled()
  accepted=true
  const other='b'.repeat(32)
  await page.getByText('按原操作号查询启动回执',{exact:true}).click()
  await page.getByLabel('原操作号',{exact:true}).fill(other)
  await page.getByRole('button',{name:'查询启动回执'}).click()
  await expect(page.getByRole('link',{name:'查看原任务'})).toBeVisible()
  await expect(page.getByText('原操作号 '+id,{exact:true})).toBeVisible()
  await expect(page.getByRole('link',{name:'查看本次任务'})).toHaveCount(0)
  await lookup.click()
  await expect(page.getByRole('link',{name:'查看本次任务'})).toHaveAttribute('href','#/tasks/'+'e'.repeat(32))
  await expect(page.getByText(/回执状态 · 排队中/)).toBeVisible()
  await expect(lookup).toHaveCount(0)
  await choose(page,'Region','USA')
  await checkOption(page.getByRole('checkbox',{name:/analyst10/}))
  await finishResearchForm(page)
  await expect(page.getByRole('button',{name:'准备另建相同任务'})).toBeVisible()
  await expect(submit).toBeDisabled()
  expect(lookups).toEqual([id,id,id,other,id])
  expect(requests).toHaveLength(1)
})

test('a changed Dataset snapshot requires a new selection or explicit removal of the restriction',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  await checkOption(page.getByRole('checkbox',{name:/analyst10/}))
  await page.route('**/api/catalog/datasets?**',route=>route.fulfill({json:mockDatasetPage({
    catalog_version:'d'.repeat(64),complete:true,categories:[],missing_universes:[],datasets:[{id:'new'}]
  },new URL(route.request().url()).searchParams)}))
  await page.getByRole('button',{name:'刷新 Dataset 目录'}).click()
  const reset=page.getByRole('button',{name:'改为不限定 Dataset'})
  await expect(reset).toBeVisible()
  const plan=page.getByRole('button',{name:/范围预检/})
  await expect(plan).toBeDisabled()
  await reset.click()
  await expect(plan).toBeEnabled()
  expect(writes).toEqual([])
})

test('prestudy allows corrections on rejection and locks only uncertain submission for receipt checks',async({page})=>{
  await installCatalogApi(page)
  const requests=[]
  await page.route('**/api/field-prestudy',route=>{
    requests.push(route.request().postDataJSON())
    if(requests.length===1)return route.fulfill({status:409,json:{code:'TASK_CHANGED',error:'字段目录已变'}})
    return route.abort('connectionreset')
  })
  await page.route('**/api/field-prestudy?operation_id=*',route=>route.fulfill({json:{
    operation_id:requests.at(-1).operation_id,accepted:false
  }}))
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await checkOption(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'}))
  const submit=page.getByRole('button',{name:'明确授权并启动真实字段诊断'})
  page.once('dialog',dialog=>dialog.accept())
  await submit.click()
  await expect(page.getByText(/请修正后重新确认/)).toBeVisible()
  await expect(submit).toBeEnabled()
  await page.getByLabel('诊断表达式总预算（可选）').fill('2')
  page.once('dialog',dialog=>dialog.accept())
  await submit.click()
  await page.getByRole('button',{name:'核对回执',exact:true}).click()
  await expect(page.getByText(/暂未查到完整/)).toBeVisible()
  await expect(submit).toBeDisabled()
  expect(requests).toHaveLength(2)
  expect(requests[0].operation_id).not.toEqual(requests[1].operation_id)
})

test('prestudy Region and Category constrain every Dataset query and invalidate prior selections',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  const browser=page.locator('.prestudy-browser')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Category','Fundamental',browser)
  await openOptions(page,'Dataset',browser)
  await expect(page.getByRole('option',{name:/analyst10/})).toHaveCount(0)
  await page.getByRole('option',{name:'fundamental20 · Fundamentals'}).click()
  await checkOption(page.getByRole('checkbox',{name:'选择字段 book_value'}))
  await choose(page,'Region','CHN')
  await expect(dropdown(page,'Dataset')).toContainText('选择待浏览 Dataset')
  await expect(page.getByRole('checkbox',{name:'选择字段 book_value'})).toHaveCount(0)
  await expect(page.getByText('已选择 0 个明确字段 / 0 个 Dataset')).toBeVisible()
  await expect(page.getByRole('combobox',{name:'Universe',exact:true})).toBeDisabled()
  await choose(page,'Delay','D1')
  await choose(page,'Universe','TOP3000')
  await openOptions(page,'Category',browser)
  await expect(page.getByRole('option',{name:'News'})).toBeVisible()
  await expect(page.getByRole('option',{name:'Fundamental'})).toHaveCount(0)
  await page.getByRole('option',{name:'News'}).click()
  const dataset=await openOptions(page,'Dataset',browser)
  await expect(page.getByRole('option',{name:/china_news/})).toBeVisible()
  await expect(page.getByRole('option',{name:/fundamental20/})).toHaveCount(0)
  await dataset.press('Escape')
  expect(reads.some(row=>row.region==='USA'&&row.category==='fundamental')).toBe(true)
  expect(reads.some(row=>row.region==='CHN'&&row.category==='news')).toBe(true)
  expect(writes).toEqual([])
})

test('prestudy shows snapshot Alpha count and coverage without confusing zero and unknown',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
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
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  await page.getByLabel('Instrument Coverage (%) 最小值',{exact:true}).fill('80')
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_revenue'})).toHaveCount(0)
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeChecked()
  expect(reads.filter(row=>row.coverage_min==='80').length).toBeGreaterThanOrEqual(2)
  await page.getByRole('button',{name:'清空筛选'}).click()
  await expect(checkboxControl(page,'选择字段 estimate_revenue')).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy filters send calendar dates unchanged and distinguish zero from an empty bound',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.setViewportSize({width:375,height:850})
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await expect(page.getByRole('group',{name:'平台字段筛选条件'})).toHaveCount(0)
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  await choose(page,'Type','MATRIX')
  const from=page.getByLabel('Date Created 起始日期')
  const to=page.getByLabel('Date Created 结束日期')
  await from.fill('2026-07-01')
  await from.press('Enter')
  await to.fill('2026-06-30')
  await to.press('Enter')
  await expect(page.getByRole('group',{name:'平台字段筛选条件'}).getByRole('alert')).toContainText('起始日期不能晚于结束日期')
  await to.fill('2026-07-02')
  await to.press('Enter')
  const read=page.waitForRequest(request=>{
    const url=new URL(request.url())
    return url.pathname==='/api/catalog/fields'&&url.searchParams.get('alpha_count_max')==='0'
  })
  await page.getByLabel('Alphas 最大值').fill('0')
  const params=new URL((await read).url()).searchParams
  expect(Object.fromEntries(params)).toMatchObject({field_type:'MATRIX',date_created_from:'2026-07-01',date_created_to:'2026-07-02'})
  expect(params.has('alpha_count_min')).toBe(false)
  await page.getByRole('button',{name:'清空筛选'}).click()
  await expect(dropdown(page,'Type')).toContainText('全部类型')
  await expect(from).toHaveValue('')
  await expect(to).toHaveValue('')
  expect(writes).toEqual([])
})

test('prestudy native platform filtering is explicit and preserves the query on bulk selection',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  await checkOption(page.getByRole('checkbox',{name:'使用平台原生筛选（联网）'}))
  await checkOption(page.getByRole('checkbox',{name:'Theme',exact:true}))
  await expect(page.getByRole('button',{name:'应用平台筛选'})).toBeEnabled()
  expect(reads.filter(r=>r.filter_source==='platform')).toHaveLength(0)
  await page.getByRole('button',{name:'应用平台筛选'}).click()
  await expect(page.getByText(/筛选来源：BRAIN 原生查询/)).toBeVisible()
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  await page.getByRole('button',{name:'全选当前搜索结果'}).click()
  await expect(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'})).toBeChecked()
  expect(reads.filter(r=>r.filter_source==='platform'&&r.theme==='1').length).toBeGreaterThanOrEqual(2)
  expect(writes).toEqual([])
})

test('prestudy explicitly refreshes the selected field partition',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  expect(reads.filter(r=>r.path==='/api/catalog/fields'&&r.refresh==='1')).toHaveLength(0)
  await page.getByRole('button',{name:'刷新平台字段目录'}).click()
  await expect.poll(()=>reads.filter(r=>r.path==='/api/catalog/fields'&&r.refresh==='1'&&r.dataset==='analyst10').length).toBe(1)
  await expect(checkboxControl(page,'选择字段 estimate_earnings')).toBeVisible()
  expect(writes).toEqual([])
})

test('prestudy shows shared capacity and submits the selected slots after explicit authorization',async({page})=>{
  await installCatalogApi(page)
  const posted=[]
  await page.route('**/api/field-prestudy',async route=>{
    posted.push(route.request().postDataJSON())
    return route.fulfill({status:202,json:{status:'ADMITTED',operation_id:posted.at(-1).operation_id,
      tasks:[{task_id:'prestudy',dataset_id:'analyst10',operation_id:'a'.repeat(32),accepted:true}]}})
  })
  await page.goto('/#/prestudy')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await checkOption(page.getByRole('checkbox',{name:'选择字段 estimate_earnings'}))
  await expect(page.getByText('可分配槽位',{exact:true})).toBeVisible()
  await expect(page.locator('.capacity-summary .amount')).toHaveText('8 / 8')
  await expect(dropdown(page,'每个 Dataset 的回测槽位')).toHaveText('2')
  await choose(page,'每个 Dataset 的回测槽位','3')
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

test('scope search commits only actual options and preserves a zero-day delay',async({page})=>{
  const {reads,writes}=await installCatalogApi(page)
  await page.route('**/api/catalog/settings**',route=>route.fulfill({json:{source:'BRAIN',scopes:[
    {region:'USA',delay:0,universes:['TOP1000','TOP3000']},
    {region:'CHN',delay:1,universes:['TOP3000']}
  ]}}))
  await page.goto('/#/catalog')
  const region=page.getByRole('combobox',{name:'Region',exact:true})
  await expect(region).toBeEnabled()
  await region.fill('US')
  await expect(page.getByRole('option',{name:'USA'})).toBeVisible()
  await expect(page.getByRole('combobox',{name:'Delay'})).toBeDisabled()
  expect(reads.filter(r=>r.path==='/api/catalog/datasets')).toEqual([])
  await region.press('ArrowDown')
  await region.press('Enter')
  await choose(page,'Delay','D0')
  await choose(page,'Universe','TOP1000')
  await expect.poll(()=>reads.filter(r=>r.path==='/api/catalog/datasets').length).toBe(1)
  expect(reads.find(r=>r.path==='/api/catalog/datasets')).toMatchObject({region:'USA',delay:'0',universe:'TOP1000'})
  await choose(page,'Region','CHN')
  await expect(page.getByRole('combobox',{name:'Universe'})).toBeDisabled()
  expect(writes).toEqual([])
})

test('research type and optional settings reset without submitting a real request',async({page})=>{
  const {writes}=await installCatalogApi(page)
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  await expect(checkboxControl(page,/analyst10/)).toBeVisible()
  await expect(page.getByRole('switch',{name:'自动持续研究'})).toBeChecked()
  await choose(page,'研究类型','指定 Alpha 优化')
  await expect(page.getByRole('textbox',{name:'来源 Alpha ID'})).toBeVisible()
  await expect(page.getByRole('button',{name:/启动研究/})).toBeDisabled()
  await choose(page,'研究类型','Super Alpha')
  await expect(page.getByRole('combobox',{name:'Super Delay'})).toBeDisabled()
  await choose(page,'研究类型','Regular / PPA')
  await expect(page.locator('.dataset-list')).toHaveCount(0)
  expect(writes).toEqual([])
})

test('named preview and confirmed launch stay separate, with one POST across clicks and reload',async({page},testInfo)=>{
  await installCatalogApi(page)
  const requests=[], launches=[], lookups=[]
  const task_id='d'.repeat(32)
  let release
  const held=new Promise(resolve=>{release=resolve})
  await page.route('**/api/plan',r=>{
    requests.push(r.request().postDataJSON())
    return r.fulfill({json:{region:'USA',delay:1}})
  })
  await page.route('**/api/launch?operation_id=*',route=>{
    lookups.push(route.request().url())
    return route.abort()
  })
  await page.route('**/api/launch',async route=>{
    const request=route.request().postDataJSON()
    launches.push(request)
    await held
    return route.fulfill({status:202,json:{accepted:true,operation_id:request.operation_id,task_id,
      initial_launch_id:'e'.repeat(32),current:{task_id,status:'running'}}})
  })
  await page.goto('/#/research')
  const name=page.getByRole('textbox',{name:'任务名称'})
  await name.fill('  美股预检  ')
  await choose(page,'Region','USA')
  await expect(page.getByText('analyst10 · Analyst estimates')).toBeVisible()
  const submit=await finishResearchForm(page)
  const lookup=page.getByRole('button',{name:'刷新本地状态并核对'})
  page.once('dialog',dialog=>dialog.accept())
  await page.getByRole('button',{name:/范围预检/}).click()
  await expect(page.getByText(/本次预检未创建研究任务/)).toBeVisible()
  expect(requests).toHaveLength(1)
  expect(requests[0]).toMatchObject({task_name:'美股预检',workflow:'regular',region:'USA',delay:1})
  await expect(lookup).toHaveCount(0)
  await expect(submit).toBeEnabled()
  expect(launches).toHaveLength(0)

  page.once('dialog',dialog=>dialog.accept())
  await submit.press('Enter')
  await expect.poll(()=>launches.length).toBe(1)
  await expect(submit).toBeDisabled()
  await page.keyboard.press('Enter')
  release()
  await expect(page.getByText('研究请求已受理',{exact:true})).toBeVisible()
  await expect(page.getByText('回执状态 · 运行中')).toBeVisible()
  const link=page.getByRole('link',{name:'查看本次任务'})
  await expect(link).toHaveAttribute('href','#/tasks/'+task_id)
  await expect(lookup).toHaveCount(0)
  await expect(page.getByText(/上次操作已发起或状态未知/)).toHaveCount(0)
  await expect(submit).toBeDisabled()
  await page.setViewportSize({width:375,height:812})
  await link.scrollIntoViewIfNeeded()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  if(process.env.WORKBENCH_SCREENSHOTS)
    await page.screenshot({path:testInfo.outputPath('accepted-research.png'),animations:'disabled'})
  await name.fill('另一项研究')
  await expect(submit).toBeEnabled()
  await name.fill('美股预检')
  const repeat=page.getByRole('button',{name:'准备另建相同任务'})
  await expect(repeat).toBeVisible()
  await expect(submit).toBeDisabled()
  await repeat.click()
  page.once('dialog',async dialog=>{
    expect(dialog.message()).toContain('另建独立任务')
    await dialog.dismiss()
  })
  await submit.click()
  await page.reload()
  await name.fill('美股预检')
  await choose(page,'Region','USA')
  await finishResearchForm(page)
  await expect(repeat).toBeVisible()
  await expect(submit).toBeDisabled()
  await expect(lookup).toHaveCount(0)
  expect(lookups).toEqual([])
  expect(launches).toHaveLength(1)
})

test('a definite rejection allows correction, while a lost response recovers only by the original ID',async({page})=>{
  await installCatalogApi(page)
  const posts=[], reads=[]
  await page.route('**/api/launch',route=>{
    posts.push(route.request().postDataJSON())
    if(posts.length===1)return route.fulfill({status:400,json:{error:'研究目标无效'}})
    return route.abort('connectionreset')
  })
  await page.route('**/api/launch?operation_id=*',route=>{
    const operation_id=new URL(route.request().url()).searchParams.get('operation_id')
    reads.push(operation_id)
    return route.fulfill({json:{operation_id,accepted:true,task_id:'c'.repeat(32),current:{status:'queued'}}})
  })
  await page.goto('/#/research')
  await choose(page,'Region','USA')
  const submit=await finishResearchForm(page)
  page.once('dialog',d=>d.accept())
  await submit.click()
  await expect(page.getByText('研究目标无效')).toBeVisible()
  await expect(submit).toBeEnabled()
  expect(reads).toEqual([])
  await page.getByLabel('研究目标',{exact:true}).fill('corrected')
  page.once('dialog',d=>d.accept())
  await submit.click()
  await expect(page.getByText('研究请求已受理',{exact:true})).toBeVisible()
  await expect(page.getByRole('button',{name:'刷新本地状态并核对'})).toHaveCount(0)
  await expect(submit).toBeDisabled()
  expect(posts).toHaveLength(2)
  expect(posts[1].operation_id).not.toBe(posts[0].operation_id)
  expect(reads).toEqual([posts[1].operation_id])
})
