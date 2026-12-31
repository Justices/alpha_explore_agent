import {checkboxControl,checkOption,choose,chooseScope,confirmModal,dropdown} from './controls.js'
import {pageByName} from '../src/app/navigation.js'
import {mockPage,mockDatasetPage} from './mock-pages.js'
import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'

const policySha='f'.repeat(64)
function alphaEntries(count=5){
  return Array.from({length:count},(_,index)=>{
    const alpha_id='AGENT-'+(index+1),candidate_id='candidate-'+(index+1)
    const evidence_sha=(index+1).toString(16).padStart(64,'0')
    const review_id='review-'+(index+1)
    return {alpha_id,candidate_id,candidate_status:'CANDIDATE',preferred_status:'PENDING_PREFERRED',
      recorded_candidate:'CANDIDATE',recorded_preferred:'PENDING_PREFERRED',review_id,current_review_id:review_id,
      audit_id:'audit-'+(index+1),policy_sha:policySha,latest_policy_sha256:policySha,evidence_sha,latest_evidence_sha256:evidence_sha,
      workflow:'regular',region:'USA',ra_fail_count:0,local_corr:.21,
      metrics:{sharpe:1.5+index/10,fitness:1.1,turnover:.2,drawdown:.1,prod:.3,self:.1,pairwise:.2},
      audit:{gate:{ra_fail_count:0,correlation_allowed:true,failures:[],pending:[]},
        preferred:{policy_version:'preferred-v1',qualified:false,thresholds:{sharpe_min:1.58},failures:[],pending:['preferred_evidence_pending']}}}
  })
}
const initialRecords={
  version:1,
  cases:[{id:'case-existing',name:'Existing Regular',workflow:'regular',phase:'scope',
    region:'USA',dataset:'analyst10',category:'analyst',delay:1,universe:'TOP3000',ppa:true}],
  alphas:[{id:'manual-existing',caseId:'case-existing',name:'Manual Alpha',
    alphaId:'MANUAL-1',metrics:{sharpe:1.2,fitness:1,turnover:.3,drawdown:.2,local:.2,prod:.1,self:.2,pairwise:.1},
    raCount:0,raFinal:'pass',raRef:'ra-ref',localRef:'local-ref',localComplete:'pass',
    corrRef:'corr-ref',pairwise:'pass',pairRef:'pair-ref',auditStatus:'candidate',auditRef:'audit-ref',
    preferredStatus:'preferred',preferredRef:'preferred-ref',fields:'close,volume',
    operators:'rank,zscore',idea:'manual hypothesis'}]
}
const recordEtag=records=>'"'+createHash('sha256').update(JSON.stringify(records)).digest('hex')+'"'
async function mockWorkbenchApi(page,{feedbackEnabled=false,cognitionEnabled=false,taskStopEnabled=false,candidateCount=5}={}){
  const writes=[],reads=[]
  const pool={status:'available',alpha_count:candidateCount,candidate_count:candidateCount,preferred_count:0}
  let records=structuredClone(initialRecords)
  let etag=recordEtag(records),taskStopRequested=false
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      let body={}
      reads.push({path,view:url.searchParams.get('view'),ids:url.searchParams.get('ids')})
      if(path==='/api/status'){
        const view=url.searchParams.get('view')
        body=view==='policy'?{qualification_policy:{status:'available',policy_sha256:policySha}}:{global_alpha_pool:pool}
      }
      else if(path==='/api/alpha-results'){
        const params=url.searchParams,source=params.get('source')
        const envelopes=source==='agent'?alphaEntries(candidateCount).map(entry=>({
          id:entry.alpha_id,alphaId:entry.alpha_id,candidateId:entry.candidate_id,entry})):
          records.alphas.map(alpha=>({id:alpha.id,alpha,case:records.cases.find(row=>row.id===alpha.caseId)}))
        const ids=params.has('ids')?JSON.parse(params.get('ids')):null
        const selected=ids?envelopes.filter(row=>ids.includes(row.id)):envelopes
        selected.sort((a,b)=>a.id.localeCompare(b.id)*(params.get('direction')==='desc'?-1:1))
        body={...mockPage(selected,params),
          options:{regions:['USA'],workflows:['regular'],statuses:['CANDIDATE'],metrics:['sharpe','fitness','turnover','drawdown']},
          ...(source==='agent'?{pool}:{revision:etag})}
      }
      else if(path==='/api/record-page'){
        const params=url.searchParams,kind=params.get('kind')
        const rows=kind==='cases'?records.cases.map(row=>({...row,alpha_count:records.alphas.filter(alpha=>alpha.caseId===row.id).length})):
          records.alphas.map(row=>({id:row.id,name:row.name,alphaId:row.alphaId,caseId:row.caseId,
            case_name:records.cases.find(item=>item.id===row.caseId)?.name,receipt_present:!!row.receipt}))
        const needle=(params.get('q')||'').toLowerCase()
        const matches=rows.filter(row=>Object.values(row).some(value=>String(value??'').toLowerCase().includes(needle)))
        matches.sort((a,b)=>a.id.localeCompare(b.id)*(params.get('direction')==='desc'?-1:1))
        body={...mockPage(matches,params),kind,source:'postgresql',writable:true,revision:etag,case_count:records.cases.length,alpha_count:records.alphas.length}
      }
      else if(path==='/api/campaigns')body=mockPage([],url.searchParams)
      else if(path==='/api/workbench-records')return route.fulfill({
        status:200,contentType:'application/json',headers:{ETag:etag,'X-Records-Scope':'project'},body:JSON.stringify(records)
      })
      else if(path==='/api/database/export'&&url.searchParams.get('id')==='manual')return route.fulfill({
        status:200,contentType:'application/octet-stream',headers:{ETag:etag},body:JSON.stringify(records)
      })
      else if(path==='/api/runtime-history')body=mockPage([],url.searchParams)
      else if(path==='/api/launch')body={status:'idle'}
      else if(path==='/api/launches')body={items:[],total:0,page:1,page_size:Number(new URL(request.url()).searchParams.get('page_size')||20),total_pages:1}
      else if(path==='/api/credentials')body={pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:feedbackEnabled||cognitionEnabled,authenticated:feedbackEnabled||cognitionEnabled}
      else if(path==='/api/tasks')body={items:taskStopEnabled?[{task_id:'1'.repeat(32),workflow:'regular',status:'running',campaign_id:'campaign-stop-1',reserved_slots:1,slots:1,pending_simulations:0,stop_requested:taskStopRequested,models:{lead:'deepseek-flash',executor:'codex-cli'}}]:[],scheduler:{reserved:taskStopEnabled?1:0,limit:8,effective_available:taskStopEnabled?7:8},platform:{pending:0}}
      else if(path==='/api/tasks/'+'1'.repeat(32)+'/detail')body={task_id:'1'.repeat(32),workflow:'regular',task_kind:'alpha',status:'running',action_launch_id:'2'.repeat(32),action_revision:'3'.repeat(64),available_actions:taskStopRequested?[]:['stop'],stop_requested:taskStopRequested,recovery_choices:[]}
      else if(path==='/api/tasks/'+'1'.repeat(32)+'/events')body={events:[]}
      else if(path==='/api/simulation-results')body={...mockPage([],url.searchParams),inventory_scope:'LOCAL_INTENT_EVIDENCE'}
      else if(path==='/api/catalog/settings')body={source:'BRAIN',scopes:[
        {region:'USA',delay:1,universes:['TOP3000']}
      ]}
      else if(path==='/api/catalog/datasets')body={source:'BRAIN',complete:true,datasets:cognitionEnabled?[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP3000']}]:[],categories:cognitionEnabled?[{id:'analyst',name:'Analyst'}]:[],missing_universes:[]}
      else if(path==='/api/models')body={entries:cognitionEnabled?[
        {id:'deepseek-flash',kind:'llm',provider:'deepseek'},
        {id:'codex-cli',kind:'agent',provider:'codex'}
      ]:[]}
      else if(path==='/api/evaluations'){
        const kind=url.searchParams.get('kind')||'candidate'
        const pageNumber=Number(url.searchParams.get('page')||1)
        const pageSize=Number(url.searchParams.get('page_size')||20)
        const sort=url.searchParams.get('sort')||'updated_at'
        const direction=url.searchParams.get('direction')||'desc'
        reads.push({kind,page:pageNumber,page_size:pageSize,sort,direction})
        body={kind,rows:[{id:'evaluation-1',current_review_id:'evaluation-1',evidence_id:'audit-1',
          alpha_id:'AGENT-1',workflow:'regular',evidence_origin:'PLATFORM_READBACK',ra_fail_count:0,
          recorded_candidate:'CANDIDATE',recorded_preferred:'PENDING_PREFERRED',
          current_candidate_status:'CANDIDATE',current_preferred_status:'PENDING_PREFERRED',
          status:kind==='candidate'?'CANDIDATE':'PENDING_PREFERRED',
          metrics:{sharpe:1.6,fitness:1.2,turnover:.2,drawdown:.1,coverage:.9,weight:.02},
          correlations:{prod:.3,self:.1,pairwise:{'peer-alpha':.2}},pairwise:.2,
          evidence_refs:{local_self_correlation:{status:'pass',value:.2,limit:.7,window_years:4,comparison_count:18,complete:true}},
          policy_current:true,qualified:kind==='candidate',failures:[],pending:[],
          policy_sha256:policySha,evidence_sha256:'1'.repeat(64),
          source_ref:'source',candidate_ref:'candidate'}],
          page:pageNumber,page_size:pageSize,total:45,total_pages:Math.max(1,Math.ceil(45/pageSize)),sort,direction}
      }
      else if(path==='/api/slots')body={available:0}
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
    if(request.method()==='POST'&&path==='/api/tasks'){
      const payload=request.postDataJSON()
      writes.push({path,method:'POST',payload})
      if(payload.action==='stop')taskStopRequested=true
      return route.fulfill({status:200,json:{task_id:payload.task_id,launch_id:payload.launch_id,
        status:'running',stop_requested_at:'2026-12-17T08:00:00Z'}})
    }
    if(request.method()==='POST'&&path==='/api/intelligence/tasks'){
      const payload=request.postDataJSON()
      writes.push({path,method:'POST',payload})
      return route.fulfill({status:202,contentType:'application/json',body:JSON.stringify({task_id:'cognition-task-1',status:'ACCEPTED'})})
    }
    if(request.method()==='POST'&&path==='/api/intelligence/feedback'){
      const payload=request.postDataJSON()
      if(payload.action==='inbox')return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
        items:[{source:'regular',workflow:'regular',task_id:'task-feedback-1',batch_ref:'batch-feedback-1',
          items:[{sha256:'a'.repeat(64),proposal:{kind:'research_feedback',alpha_id:'ALPHA-FB-1',
            field_ids:['analyst_revision_ratio'],hypothesis:'analyst revisions predict future returns'},
            publication:{status:'PENDING_REVIEW',review_note:'',can_publish:true}}]}],
        next_cursor:null,scanned:1,unavailable_records:0,tasks_scanned:1,sources_scanned:1,unavailable_sources:0,
        consistency:'LIVE_SCAN'
      })})
      writes.push({path,method:'POST',payload})
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
        status:payload.action==='publish'?'PUBLISHED':'REVIEW_RECORDED'
      })})
    }
    if(request.method()==='POST'&&path==='/api/workbench-records'){
      const payload=request.postDataJSON()
      writes.push({path,headers:request.headers(),payload})
      records=payload
      etag=recordEtag(records)
      return route.fulfill({status:200,contentType:'application/json',headers:{ETag:etag},
        body:JSON.stringify({saved:true,case_count:records.cases.length,alpha_count:records.alphas.length})})
    }
    writes.push({path,method:request.method()})
    return route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({error:'E2E mock rejects all non-record writes'})})
  })
  Object.defineProperty(writes,'reads',{value:reads,enumerable:false})
  return writes
}

test('all migrated routes render without issuing platform writes',async({page})=>{
  const writes=await mockWorkbenchApi(page),pageErrors=[]
  page.on('pageerror',error=>pageErrors.push(error.message))
  page.on('console',message=>{if(message.type()==='error')console.log('BROWSER_CONSOLE_ERROR',message.text())})
  page.on('requestfailed',request=>console.log('BROWSER_REQUEST_FAILED',request.url(),request.failure()?.errorText))
  const response=await page.goto('/#/overview')
  console.log('E2E_BOOT',JSON.stringify({status:response?.status(),url:page.url(),title:await page.title(),
    body:(await page.locator('body').innerText()).slice(0,1000),pageErrors}))
  await expect(page.locator('#app .layout')).toBeVisible()
  await expect(page.getByRole('link',{name:/旧版完整工作台/})).toHaveCount(0)
  await expect(page.locator('main h1')).toHaveText('Alpha 研究工作台')
  const routes=[
    ['Alpha 研究','研究任务','研究任务'],
    ['数据画像','字段画像','字段画像'],
    ['研究知识','研究方向','研究方向'],
    ['研究成果','回测成果','项目回测成果'],
    ['系统管理','系统管理','系统配置与运行']
  ]
  await expect(page.locator('aside nav > a.domain-link')).toHaveCount(6)
  for(const [domain,label,title] of routes){
    await page.locator('aside nav').getByRole('link',{name:domain,exact:true}).click()
    await expect(page.locator('main h1')).toHaveText(title)
    if(domain==='数据画像'){
      await page.locator('aside nav').getByRole('link',{name:'归类与画像构建',exact:true}).click()
      await expect(page.locator('main h1')).toHaveText('数据认知构建')
    }
  }
  for(const [path,title] of [['/research','创建 Alpha 研究'],['/tasks/history','历史研究证据'],['/data/build','数据认知构建'],['/data-intelligence','数据集画像与分类'],['/catalog','平台范围与目录'],['/knowledge/methods','研究方法与信号模式'],['/feedback','研究反馈复核'],['/candidates','候选 Alpha'],['/results/preferred','优选 Alpha'],['/audit','资格审核历史'],['/records','人工研究记录'],['/compare','Alpha 指标对比'],['/prestudy','字段预研']]){
    await page.goto('/#'+path)
    await expect(page.locator('main h1')).toHaveText(title)
  }
  expect(writes).toEqual([])
  expect(pageErrors).toEqual([])
})

for(const width of [1440,375]){
  test('all workbench views load independently at '+width+'px without clipped controls or writes',async({page},testInfo)=>{
    test.setTimeout(120_000)
    const errors=[]
    page.on('pageerror',error=>errors.push(error.message))
    page.on('response',response=>{
      if(new URL(response.url()).pathname.startsWith('/assets/')&&!response.ok())errors.push(response.url())
    })
    const writes=await mockWorkbenchApi(page,{taskStopEnabled:true})
    await page.setViewportSize({width,height:900})
    for(const {path,name,title} of Object.values(pageByName)){
      await test.step(title,async()=>{
        // A fresh document catches styles that previously arrived via another route.
        await page.goto('about:blank')
        await page.goto('/#'+path.replace(':taskId','1'.repeat(32)))
        await expect(page.getByRole('heading',{level:1})).toHaveText(title)
        await expect(page.locator('.page-body .panel').first()).toBeVisible()
        await expect(page.locator('.page-body :is(.el-icon,.el-button,.el-select,.el-tag,.el-empty):visible').first()).toBeVisible()
        await expect.poll(()=>page.evaluate(()=>{
          const clipped=[...document.querySelectorAll('main .panel,main .form-grid,main .form-row')]
            .filter(node=>node.scrollWidth>node.clientWidth+1)
          return {overflow:document.documentElement.scrollWidth>innerWidth,clipped:clipped.map(el=>el.className)}
        })).toEqual({overflow:false,clipped:[]})
        if(process.env.WORKBENCH_SCREENSHOTS){
          await page.screenshot({path:testInfo.outputPath(name+'.png'),animations:'disabled',fullPage:true})
        }
        expect(errors).toEqual([])
      })
    }
    expect(writes).toHaveLength(0)
  })
}

test('changing build mode resets selection and keeps explicit model authorization separate',async({page})=>{
  const writes=await mockWorkbenchApi(page,{cognitionEnabled:true})
  await page.setViewportSize({width:375,height:850})
  await page.goto('/#/data/build?region=USA&delay=1&universe=TOP3000')
  await page.getByRole('button',{name:'读取平台范围'}).click()
  await expect(dropdown(page,'Category')).toBeVisible()
  await page.getByText('多 Dataset 画像',{exact:true}).click()
  const plan=page.getByRole('button',{name:'制定所选 Dataset 计划'})
  await expect(plan).toBeDisabled()
  await checkOption(page.getByRole('checkbox',{name:'选择 analyst10'}))
  await expect(plan).toBeEnabled()
  await page.getByText('按字段清单',{exact:true}).click()
  const explicit=page.getByLabel(/每行先填写 Dataset ID/)
  await explicit.fill('analyst10 field1 field1')
  await expect(page.getByRole('button',{name:'制定字段计划'})).toBeDisabled()
  await explicit.fill('analyst10 field1')
  await page.getByRole('button',{name:'制定字段计划'}).click()
  await expect(page.getByRole('button',{name:'启动认知任务'})).toBeDisabled()
  await expect(page.getByRole('radiogroup',{name:'建设目标'}).getByRole('radio').first()).toBeDisabled()
  await page.getByRole('button',{name:'关闭',exact:true}).click()
  await page.getByText('多 Dataset 画像',{exact:true}).click()
  await expect(page.getByRole('checkbox',{name:'选择 analyst10'})).not.toBeChecked()
  await expect(plan).toBeDisabled()
  expect(writes).toHaveLength(0)
})

test('profile plans keep selected Dataset IDs across pages and reject a changed catalog',async({page})=>{
  const writes=await mockWorkbenchApi(page,{cognitionEnabled:true})
  const datasets=Array.from({length:21},(_,i)=>({id:'member'+String(i+1).padStart(2,'0')}))
  let version='a'.repeat(64)
  await page.route('**/api/catalog/datasets?**',route=>route.fulfill({json:mockDatasetPage({
    source:'BRAIN',complete:true,missing_universes:[],catalog_version:version,snapshot_sha256:version,
    datasets,categories:[]},new URL(route.request().url()).searchParams)}))
  await page.goto('/#/data/build?region=USA&delay=1&universe=TOP3000&target=scope')
  const button=name=>page.getByRole('button',{name,exact:true})
  await button('读取平台范围').click()
  await expect(page.getByText(/全范围共 21 个 Dataset/)).toBeVisible()
  await page.getByText('多 Dataset 画像',{exact:true}).click()
  await checkOption(page.getByRole('checkbox',{name:'选择 member01'}))
  await button('末页').click()
  await checkOption(page.getByRole('checkbox',{name:'选择 member21'}))
  const plan=button('制定所选 Dataset 计划')
  await plan.click()
  await page.getByText('核对所选目标',{exact:true}).click()
  const target=page.locator('details[open] pre.detail').filter({hasText:'dataset_ids'})
  await expect(target).toBeVisible()
  expect(JSON.parse(await target.innerText())).toEqual({kind:'datasets',dataset_ids:['member01','member21']})
  await button('关闭').click()
  version='b'.repeat(64)
  await button('读取 Dataset 目录').click()
  await expect(page.getByText('Dataset 目录已变化，请重新选择画像目标。')).toBeVisible()
  await expect(plan).toBeDisabled()
  await page.getByText('按字段清单',{exact:true}).click()
  const input=page.getByLabel(/每行先填写 Dataset ID/)
  await input.fill('missing field1')
  await button('制定字段计划').click()
  await expect(page.getByText(/当前目录中没有这些 Dataset/)).toBeVisible()
  await input.fill('member01 field1\nmember21 field2')
  await button('制定字段计划').click()
  await expect(button('启动认知任务')).toBeDisabled()
  expect(writes).toHaveLength(0)
})

test('candidate filters preserve an explicit zero and reset the all option',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/candidates')
  await expect(dropdown(page,'Region')).toContainText('全部 Region')
  await choose(page,'Region','USA')
  await page.getByText('更多指标筛选').press('Enter')
  await page.route(url=>url.pathname==='/api/alpha-results'&&url.searchParams.has('maxTurnover'),
    route=>route.fulfill({json:{...mockPage([],new URL(route.request().url()).searchParams),
      options:{regions:['USA'],workflows:['regular'],statuses:['CANDIDATE'],metrics:['turnover']},
      pool:{status:'available',alpha_count:5,candidate_count:5,preferred_count:0}}}),{times:1})
  const query=page.waitForRequest(request=>{
    const url=new URL(request.url())
    return url.pathname==='/api/alpha-results'&&url.searchParams.get('region')==='USA'&&url.searchParams.get('maxTurnover')==='0'
  })
  await page.getByLabel('Turnover ≤').fill('0')
  await query
  await expect(page.getByText('没有匹配的候选 Alpha。')).toBeVisible()
  await page.getByRole('button',{name:'清空筛选'}).click()
  await expect(dropdown(page,'Region')).toContainText('全部 Region')
  await expect(page.getByLabel('Turnover ≤')).toHaveValue('')
  await expect(page.getByRole('checkbox',{name:'选择 AGENT-1 对比'})).toBeEnabled()
  expect(writes).toHaveLength(0)
})

test('profile build binds authorized partial plan to the original budget and operation',async({page})=>{
  await mockWorkbenchApi(page,{cognitionEnabled:true})
  const sha='5'.repeat(64),scope={region:'USA',delay:1,universe:'TOP3000'},previews=[],starts=[]
  await page.route('**/api/catalog/datasets?**',route=>route.fulfill({json:mockDatasetPage({
    ...scope,source:'BRAIN',complete:true,missing_universes:[],snapshot_sha256:sha,
    datasets:[{id:'d1',name:'Estimates'}],categories:[]},new URL(route.request().url()).searchParams)}))
  await page.route('**/api/catalog/pull',route=>route.fulfill({json:{status:'RETAINED',catalog_sha256:sha,scope,targets_total:1}}))
  await page.route('**/api/intelligence/profile-plans',route=>{
    const payload=route.request().postDataJSON()
    previews.push(payload)
    return route.fulfill({json:{plan_id:payload.operation_id,mode:payload.mode,status:'PARTIAL',
      catalog_sha256:sha,plan_sha256:'6'.repeat(64),planned_items:103,pack_count:2,dataset_count:1,
      targets_total:101,blockers:[],missing_partitions:[],sample_count:10,estimated_model_calls:101,
      budget_pending:100,effective_budget:{max_model_calls:1,max_reported_tokens:payload.max_reported_tokens}}})
  })
  await page.route('**/api/intelligence/tasks',route=>{
    const request=route.request().postDataJSON()
    starts.push(request)
    return route.fulfill({status:202,json:{task_id:request.operation_id}})
  })
  await page.goto('/#/data/build?region=USA&delay=1&universe=TOP3000&target=scope')
  await page.getByRole('button',{name:'读取平台范围'}).click()
  await page.getByRole('button',{name:'制定全范围分类计划'}).click()
  await choose(page,'Lead 模型','deepseek-flash · llm / deepseek')
  await choose(page,'Executor 模型','codex-cli · agent / codex')
  const budget=page.getByLabel('已报告 token 预算')
  await budget.fill('500')
  const preview=page.getByRole('button',{name:'归档当前目录并预览计划'})
  await preview.click()
  const accept=page.getByLabel('我接受本次部分覆盖和未处理范围')
  await expect(checkboxControl(page,'我接受本次部分覆盖和未处理范围')).toBeVisible()
  await budget.fill('800')
  await expect(accept).toHaveCount(0)
  await preview.click()
  await checkOption(accept)
  const submit=page.getByRole('button',{name:'启动认知任务'})
  await expect(submit).toBeDisabled()
  await checkOption(page.getByLabel('我授权执行以上封存计划'))
  await submit.click()
  await expect(page.getByRole('status').filter({hasText:'认知任务已受理'})).toBeVisible()
  expect(previews).toHaveLength(2)
  expect(previews[0].operation_id).not.toBe(previews[1].operation_id)
  expect(starts).toHaveLength(1)
  expect(starts[0]).toMatchObject({accept_partial:true,plan_sha256:'6'.repeat(64),operation_id:previews[1].operation_id})
})

test('scope Dataset classification separates native membership and drops expired member pages',async({page})=>{
  const writes=await mockWorkbenchApi(page,{cognitionEnabled:true})
  const scope={region:'USA',delay:1,universe:'TOP3000'}
  const datasets=[{id:'analyst10',name:'Analyst estimates',categories:['analyst']},
    {id:'opaque',name:'Other source',categories:[]}]
  const taxonomy='a'.repeat(64),catalog='b'.repeat(64)
  let expired=false
  await page.route('**/api/catalog/datasets?**',route=>route.fulfill({json:mockDatasetPage({
    ...scope,source:'BRAIN',complete:true,missing_universes:[],datasets,
    categories:[{id:'analyst',name:'Analyst'}]},new URL(route.request().url()).searchParams)}))
  await page.route('**/api/data-profiles/structure?**',route=>{
    const params=new URL(route.request().url()).searchParams
    if(params.get('kind')==='categories'){
      return route.fulfill({json:{view:'categories',scope,complete:true,category_count:1,
        unique_dataset_count:2,uncategorized_count:1,...mockPage([{id:'analyst',name:'Analyst',dataset_count:1}],params),
        scope_dataset_taxonomy:expired?{status:'STALE'}:{status:'PROPOSED',sha256:taxonomy,catalog_sha256:catalog,
          coverage:{total:2,classified:1,unclassified:1,conflicting:0},sample_count:1,
          profile:{catalog_sha256:catalog,rule_version:'c'.repeat(64),semantic_claims:[]}}}})
    }
    if(expired)return route.fulfill({status:409,json:{error:'目录已变化，请重新查询分类概览'}})
    const member={...datasets[1],category_id:null,classification_status:'UNCLASSIFIED',
      classification:[],conflicting_axes:[]}
    return route.fulfill({json:{view:'scope_members',scope,version:'d'.repeat(64),
      catalog_sha256:catalog,taxonomy_sha256:taxonomy,filter:params.get('filter'),...mockPage([member],params)}})
  })
  await page.goto('/#/data-intelligence')
  await chooseScope(page,'USA','D1','TOP3000')
  await page.getByRole('button',{name:'查询',exact:true}).click()
  const overview=page.getByRole('region',{name:'全范围 Dataset 经济分类'})
  await expect(overview).toContainText('覆盖率 50%')
  await expect(overview).toContainText('规则发现样本 1')
  await overview.getByRole('button',{name:'平台未归属 1'}).click()
  const table=overview.getByRole('table',{name:'全范围分类成员'})
  await expect(table).toContainText('opaque')
  await expect(table).toContainText('未分类')
  expired=true
  await overview.getByRole('button',{name:'搜索成员'}).click()
  await expect(overview.getByRole('alert')).toContainText('目录已变化')
  await expect(table).toHaveCount(0)
  await overview.getByRole('button',{name:'重读分类概览'}).click()
  await expect(overview).toContainText('原分类无法用于当前范围')
  await expect(overview).not.toContainText('50%')
  expect(writes).toEqual([])
})

test('audit history exposes all stored metrics and gate evidence without recalculating qualification',async({page})=>{
  await mockWorkbenchApi(page)
  await page.goto('/#/audit')
  const candidatePanel=page.locator('.panel').filter({has:page.getByRole('heading',{name:'Candidate 审核历史 · 只读'})})
  await expect(candidatePanel).toBeVisible()
  await expect(candidatePanel.getByText('0.1 / 0.9 / 0.02')).toHaveCount(0)
  await candidatePanel.getByRole('button',{name:/列设置/}).click()
  const settings=page.getByRole('dialog',{name:/列设置/})
  for(const name of ['Drawdown / Coverage / Weight','PC / SC / Pairwise','本地自相关预检'])
    await settings.getByText(name,{exact:true}).click()
  await settings.getByRole('button',{name:'完成'}).click()
  await expect(settings).not.toBeVisible()
  await expect(candidatePanel.getByText('0.1 / 0.9 / 0.02')).toBeVisible()
  await expect(candidatePanel.getByText('pass / 0.2 / 0.7')).toBeVisible()
  await expect(candidatePanel.getByText(/peer-alpha 0\.2/)).toBeVisible()
  const detail=candidatePanel.locator('details').filter({hasText:'审核 / 证据明细'}).first()
  await detail.locator('summary').click()
  await expect(detail.locator('pre.detail')).toContainText('candidate_failures')
  await expect(detail.locator('pre.detail')).toContainText('current_review_id')
  await expect(detail.locator('pre.detail')).toContainText('audit-1')
})

test('audit history sorting, paging and page size remain independent per list',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/audit')
  const candidate=page.locator('.panel').filter({has:page.getByRole('heading',{name:'Candidate 审核历史 · 只读'})})
  const preferred=page.locator('.panel').filter({has:page.getByRole('heading',{name:'Preferred 复核历史 · 只读'})})
  await expect(candidate.getByText('共 45 条')).toBeVisible()
  await candidate.getByRole('button',{name:'下页'}).click()
  await expect.poll(()=>writes.reads.some(x=>x.kind==='candidate'&&x.page===2)).toBe(true)
  await choose(page,'排序','Sharpe',candidate)
  await expect.poll(()=>writes.reads.some(x=>x.kind==='candidate'&&x.page===1&&x.sort==='sharpe')).toBe(true)
  await candidate.getByRole('button',{name:'降序 ↓'}).click()
  await expect.poll(()=>writes.reads.some(x=>x.kind==='candidate'&&x.direction==='asc')).toBe(true)
  await choose(page,'每页','50',candidate)
  await expect.poll(()=>writes.reads.some(x=>x.kind==='candidate'&&x.page_size===50)).toBe(true)
  await page.getByRole('button',{name:'Preferred 复核',exact:true}).click()
  await expect(preferred.getByText('共 45 条')).toBeVisible()
  await preferred.getByRole('button',{name:'下页'}).click()
  await expect.poll(()=>writes.reads.some(x=>x.kind==='preferred'&&x.page===2)).toBe(true)
  expect(writes.reads.some(x=>x.kind==='candidate'&&x.page===1&&x.page_size===50)).toBe(true)
  expect(writes).toHaveLength(0)
})

test('global refresh reloads only the visible audit history without requesting the legacy full status',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/audit')
  const candidate=page.locator('.panel').filter({has:page.getByRole('heading',{name:'Candidate 审核历史 · 只读'})})
  const preferred=page.locator('.panel').filter({has:page.getByRole('heading',{name:'Preferred 复核历史 · 只读'})})
  await expect(candidate.getByText('共 45 条')).toBeVisible()
  await expect(preferred).toHaveCount(0)
  await expect(page.getByRole('button',{name:'刷新状态'})).toBeEnabled()
  const beforeCandidate=writes.reads.filter(row=>row.kind==='candidate').length
  const beforePreferred=writes.reads.filter(row=>row.kind==='preferred').length
  await page.getByRole('button',{name:'刷新状态'}).click()
  await expect.poll(()=>writes.reads.filter(row=>row.kind==='candidate').length).toBeGreaterThan(beforeCandidate)
  expect(writes.reads.filter(row=>row.kind==='preferred').length).toBe(beforePreferred)
  await page.getByRole('button',{name:'Preferred 复核',exact:true}).click()
  await expect(preferred.getByText('共 45 条')).toBeVisible()
  expect(writes.reads.some(row=>row.path==='/api/status')).toBe(false)
  await page.getByText('查看当前审核策略').click()
  await expect(page.getByText(/当前版本/)).toBeVisible()
  expect(writes.reads.filter(row=>row.path==='/api/status'&&row.view==='policy')).toHaveLength(1)
  expect(writes.reads.some(row=>row.path==='/api/status'&&!row.view)).toBe(false)
  expect(writes).toHaveLength(0)
})

test('Candidate filters, evidence matching and four-item comparison work in the browser',async({page})=>{
  await mockWorkbenchApi(page)
  await page.goto('/#/candidates')
  await expect(page.getByRole('heading',{name:'候选 Alpha 列表'})).toBeVisible()
  await expect(page.getByText('0.21',{exact:true}).first()).toBeVisible()
  const evidenceDetails=page.locator('details').filter({hasText:'AGENT-1 · 研究与证据详情'})
  await evidenceDetails.locator('summary').click()
  await expect(evidenceDetails.getByText(/RA 失败项/)).toBeVisible()
  await expect(evidenceDetails.locator('pre.detail')).toHaveCount(0)
  await evidenceDetails.getByText('核对原始证据').click()
  await expect(evidenceDetails.locator('pre.detail')).toContainText('local_self_correlation')
  await expect(evidenceDetails.locator('pre.detail')).toContainText('preferred-v1')
  await expect(evidenceDetails.locator('pre.detail')).toContainText('preferred_evidence_pending')
  await expect(evidenceDetails.locator('pre.detail')).toContainText('audit-1')
  await page.route(url=>url.pathname==='/api/alpha-results'&&url.searchParams.get('q')==='AGENT-1',
    route=>route.fulfill({json:{...mockPage([{id:'AGENT-1',alphaId:'AGENT-1',candidateId:'candidate-1',entry:alphaEntries(1)[0]}],
      new URL(route.request().url()).searchParams),
      options:{regions:['USA'],workflows:['regular'],statuses:['CANDIDATE'],metrics:['sharpe']},
      pool:{status:'available',alpha_count:5,candidate_count:5,preferred_count:0}}}),{times:1})
  await page.getByPlaceholder('搜索标识').fill('AGENT-1')
  await expect(checkboxControl(page,'选择 AGENT-1 对比')).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'选择 AGENT-2 对比'})).toHaveCount(0)
  await page.getByPlaceholder('搜索标识').fill('')
  for(let i=1;i<=4;i++)await checkOption(page.getByRole('checkbox',{name:'选择 AGENT-'+i+' 对比'}))
  await expect(page.getByRole('checkbox',{name:'选择 AGENT-5 对比'})).toBeDisabled()
  await page.getByRole('button',{name:'对比所选（4/4）'}).click()
  await expect(page.locator('main h1')).toHaveText('Alpha 指标对比')
  await expect(page.getByText('已选择 4/4')).toBeVisible()
  for(let i=1;i<=4;i++)await expect(page.getByRole('columnheader',{name:'AGENT-'+i,exact:true})).toBeVisible()
})

test('manual Case and Alpha creation use the latest ETag and preserve research fields',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/records')
  await page.getByRole('button',{name:'新建手工任务'}).click()
  await page.getByLabel('任务名称').fill('E2E Regular')
  await page.getByLabel('Region').fill('usa')
  await page.getByLabel('Dataset ID（可多个，逗号分隔）').fill('analyst10')
  await page.getByLabel('Category（可选）').fill('analyst')
  await page.getByLabel('Universe（可选）').fill('TOP3000')
  await checkOption(page.getByLabel('显式 PPA Profile'))
  await page.getByLabel('研究目标').fill('analyst revision persistence')
  await page.getByRole('button',{name:'保存手工任务'}).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')
  expect(writes).toHaveLength(1)
  expect(writes[0].headers['if-match']).toBe(recordEtag(initialRecords))
  const createdCase=writes[0].payload.cases.find(row=>row.name==='E2E Regular')
  expect(createdCase).toMatchObject({workflow:'regular',region:'USA',dataset:'analyst10',
    category:'analyst',delay:1,universe:'TOP3000',ppa:true})

  await page.getByRole('button',{name:'新建手工 Alpha'}).click()
  await choose(page,'关联研究任务','E2E Regular / regular')
  await page.getByLabel('Alpha 名称').fill('E2E Alpha')
  await page.getByLabel('BRAIN Alpha ID（可选）').fill('E2E-BRAIN-ALPHA')
  await page.getByLabel('有效 Dataset（可选）').fill('analyst10')
  await page.getByLabel('有效 Category（可选）').fill('analyst')
  await page.getByLabel('有效 Delay（可选）').fill('1')
  await page.getByLabel('有效 Universe（可选）').fill('TOP3000')
  await page.getByLabel('表达式 / Selection / Combo').fill('rank(close)')
  await page.getByLabel('数据字段').fill('close,volume')
  await page.getByLabel('操作符及组合').fill('rank,zscore')
  await page.getByLabel('PPA 操作符调用次数').fill('3')
  await page.getByLabel('Idea').fill('revision persistence')
  await page.getByLabel('Rationale for data used').fill('forward-looking estimates')
  await page.getByLabel('Rationale for operators used').fill('cross-sectional normalization')
  await page.getByLabel('经济含义、失效条件与不确定性').fill('underreaction to revisions')
  await page.getByRole('button',{name:'保存手工 Alpha（审核待补）'}).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')
  expect(writes).toHaveLength(2)
  expect(writes[1].headers['if-match']).toBe(recordEtag(writes[0].payload))
  const createdAlpha=writes[1].payload.alphas.find(row=>row.name==='E2E Alpha')
  expect(createdAlpha).toMatchObject({alphaId:'E2E-BRAIN-ALPHA',dataset:'analyst10',
    category:'analyst',delay:1,universe:'TOP3000',operatorCount:3,
    fields:'close,volume',operators:'rank,zscore',
    dataReason:'forward-looking estimates',operatorReason:'cross-sectional normalization',
    economics:'underreaction to revisions',raFinal:'pending',auditStatus:'pending'})
})


test('JSON export and merge import preserve v1 records and reject ID conflicts without writes',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/records')
  const downloadPromise=page.waitForEvent('download')
  await page.getByRole('button',{name:'JSON 导出'}).click()
  const download=await downloadPromise
  expect(download.suggestedFilename()).toBe('alpha-research-workbench-v1.json')
  const exported=JSON.parse(await readFile(await download.path(),'utf8'))
  expect(exported).toMatchObject({version:1,cases:[{id:'case-existing'}],alphas:[{id:'manual-existing'}]})

  const imported={
    version:1,
    cases:[{id:'case-imported',name:'Imported Super',workflow:'super',phase:'scope',region:'USA',delay:0}],
    alphas:[{id:'alpha-imported',caseId:'case-imported',name:'Imported Alpha',
      expression:'rank(close)',fields:'close',operators:'rank',metrics:{sharpe:1.4}}]
  }
  await page.locator('input[type="file"]').setInputFiles({
    name:'records.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(imported))
  })
  await confirmModal(page)
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')
  expect(writes).toHaveLength(1)
  expect(writes[0].headers['if-match']).toBe(recordEtag(initialRecords))
  expect(writes[0].payload.cases.map(row=>row.id)).toEqual(['case-existing','case-imported'])
  expect(writes[0].payload.alphas.map(row=>row.id)).toEqual(['manual-existing','alpha-imported'])

  const conflict={
    version:1,cases:[{id:'case-existing',name:'attempted overwrite',workflow:'regular',phase:'scope',region:'CHN'}],alphas:[]
  }
  await page.locator('input[type="file"]').setInputFiles({
    name:'conflict.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(conflict))
  })
  await expect(page.getByRole('alert')).toContainText('研究任务存在同 ID 的不同版本')
  expect(writes).toHaveLength(1)
})


test('manual Case editor opens, preserves locked scope and appends phase history',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/records')
  await page.getByRole('button',{name:'查看与编辑研究任务'}).click()
  await expect(page.getByRole('heading',{name:'编辑手工研究任务'})).toBeVisible()
  await expect(page.getByLabel('Dataset（创建时锁定）')).toHaveValue('analyst10')
  await expect(page.getByLabel('Delay（创建时锁定）')).toHaveValue('1')
  await choose(page,'研究阶段','假设与构建')
  await page.getByLabel('有效组合、已探索、未探索与未解决项').fill('analyst10 已完成第一轮探索')
  await page.getByRole('button',{name:'保存研究任务'}).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')
  expect(writes).toHaveLength(1)
  expect(writes[0].payload.cases[0]).toMatchObject({
    id:'case-existing',workflow:'regular',region:'USA',dataset:'analyst10',
    category:'analyst',delay:1,universe:'TOP3000',phase:'hypothesis',
    coverage:'analyst10 已完成第一轮探索'
  })
  expect(writes[0].payload.cases[0].history.at(-1).phase).toBe('hypothesis')
})

test('editing a performance metric preserves terminal RA and invalidates downstream audit evidence',async({page})=>{
  const writes=await mockWorkbenchApi(page)
  await page.goto('/#/records')
  await page.getByRole('button',{name:'编辑与审核证据'}).click()
  await page.getByLabel('sharpe',{exact:true}).fill('1.9')
  await page.getByRole('button',{name:'保存并按依赖链失效证据'}).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')
  expect(writes).toHaveLength(1)
  const alpha=writes[0].payload.alphas.find(row=>row.id==='manual-existing')
  expect(alpha.raCount).toBe(0)
  expect(alpha.raFinal).toBe('pass')
  expect(alpha.raRef).toBe('ra-ref')
  expect(alpha.metrics.sharpe).toBe(1.9)
  for(const key of ['local','prod','self','pairwise'])expect(alpha.metrics[key]).toBeUndefined()
  for(const key of ['localRef','corrRef','pairRef','auditRef','preferredRef','auditStatus','preferredStatus'])
    expect(alpha[key]).toBeNull()
})


test('feedback review requires a note and explicit confirmation, then locks writes until reread',async({page})=>{
  const writes=await mockWorkbenchApi(page,{feedbackEnabled:true})
  await page.goto('/#/feedback')
  await page.getByRole('button',{name:'从首页重新扫描'}).click()
  await expect(page.getByRole('heading',{name:'Regular 研究 · 1 项反馈'})).toBeVisible()
  await page.getByText('核对来源任务和批次').click()
  await expect(page.getByText(/task-feedback-1 · batch-feedback-1/)).toBeVisible()
  await page.locator('.feedback-proposal > summary').click()
  const accept=page.getByRole('button',{name:'接受本条反馈'})
  await accept.click()
  await expect(page.getByRole('alert')).toContainText('复核依据不能为空')
  expect(writes).toHaveLength(0)
  await page.getByLabel('复核依据（必填）').fill('已核对原任务冻结证据；仅作为建议性知识，不代表预测效应。')
  await accept.click()
  await confirmModal(page,{accept:false})
  expect(writes).toHaveLength(0)
  await accept.click()
  await confirmModal(page)
  await expect(page.locator('p.notice[role="status"]')).toContainText('REVIEW_RECORDED')
  await expect(page.getByText(/上次写入已发出或结果未知/)).toBeVisible()
  await expect(accept).toBeDisabled()
  expect(writes).toHaveLength(1)
  expect(writes[0]).toMatchObject({path:'/api/intelligence/feedback',payload:{
    action:'accept',task_id:'task-feedback-1',batch_ref:'batch-feedback-1',
    sha256:'a'.repeat(64),review_note:'已核对原任务冻结证据；仅作为建议性知识，不代表预测效应。'
  }})
})

test('regular feedback publication requires a separate confirmation and the original identity', async({page})=>{
  const writes=await mockWorkbenchApi(page,{feedbackEnabled:true})
  await page.goto('/#/feedback')
  await page.getByRole('button',{name:'从首页重新扫描'}).click()
  await page.locator('.feedback-proposal > summary').click()
  const publish=page.getByRole('button',{name:'采纳并发布为研究建议'})
  await page.getByLabel('复核依据（必填）').fill('原始字段和回测回执均已核对')
  await publish.click()
  await expect(page.getByText(/后续同范围研究可引用这条建议/)).toBeVisible()
  await confirmModal(page,{accept:false})
  expect(writes).toHaveLength(0)
  await publish.click()
  await confirmModal(page)
  await expect(page.locator('p.notice[role="status"]')).toContainText('PUBLISHED')
  expect(writes).toHaveLength(1)
  expect(writes[0].payload).toMatchObject({
    action:'publish',source:'regular',task_id:'task-feedback-1',batch_ref:'batch-feedback-1',sha256:'a'.repeat(64)
  })
  await expect(publish).toBeDisabled()
  await expect(page.getByRole('button',{name:'接受本条反馈'})).toBeDisabled()
})

test('feedback reread never exposes a retired generation retry',async({page})=>{
  const writes=await mockWorkbenchApi(page,{feedbackEnabled:true})
  await page.goto('/#/feedback')
  await page.getByRole('button',{name:'从首页重新扫描'}).click()
  await expect(page.getByRole('heading',{name:'Regular 研究 · 1 项反馈'})).toBeVisible()
  await expect(page.getByRole('button',{name:'按冻结证据重试'})).toHaveCount(0)
  expect(writes).toHaveLength(0)
})

test('a lost cognition response requires a read of the original operation and never starts a second task',async({page})=>{
  await mockWorkbenchApi(page,{cognitionEnabled:true})
  const posts=[]
  await page.route('**/api/intelligence/tasks',route=>{
    posts.push(route.request().postDataJSON())
    return route.abort('connectionreset')
  })
  await page.route('**/api/launch?operation_id=*',route=>{
    const id=new URL(route.request().url()).searchParams.get('operation_id')
    return route.fulfill({json:{operation_id:id,accepted:true,task_id:id,deleted:false}})
  })
  await page.goto('/#/intelligence')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await page.getByRole('button',{name:'启动独立研究认知'}).click()
  await choose(page,'Lead 模型','deepseek-flash · llm / deepseek')
  await choose(page,'Executor 模型','codex-cli · agent / codex')
  await checkOption(page.getByLabel('我明确授权本次模型调用；不授权 Simulation、Alpha 提交或平台写操作'))
  await page.getByRole('button',{name:'启动认知任务'}).click()
  await expect(page.getByRole('button',{name:'使用原操作标识重试'})).toBeDisabled()
  await page.getByText('按原操作号查询受理结果',{exact:true}).click()
  await page.getByRole('button',{name:'查询受理回执'}).click()
  await expect(page.getByRole('link',{name:'查看原任务'})).toHaveAttribute('href','#/tasks/'+posts[0].operation_id)
  expect(posts).toHaveLength(1)
})

test('research cognition requires explicit model-call consent and sends the selected scope and operation id',async({page})=>{
  const writes=await mockWorkbenchApi(page,{cognitionEnabled:true})
  await page.goto('/#/intelligence')
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','analyst10 · Analyst estimates')
  await page.getByRole('button',{name:'启动独立研究认知'}).click()
  await expect(page.getByRole('heading',{name:'研究认知 · 独立任务授权'})).toBeVisible()
  await choose(page,'Lead 模型','deepseek-flash · llm / deepseek')
  await choose(page,'Executor 模型','codex-cli · agent / codex')
  await page.getByLabel('语义样本上限（1–100）').fill('24')
  await checkOption(page.getByLabel('生成独立研究方法和信号模式建议（额外 1 次模型调用）'))
  const submit=page.getByRole('button',{name:'启动认知任务'})
  await expect(submit).toBeDisabled()
  await checkOption(page.getByLabel('我明确授权本次模型调用；不授权 Simulation、Alpha 提交或平台写操作'))
  await expect(submit).toBeEnabled()
  await submit.click()
  await expect(page.getByRole('status').filter({hasText:'研究认知任务已受理：cognition-task-1'})).toBeVisible()
  expect(writes).toHaveLength(1)
  expect(writes[0].path).toBe('/api/intelligence/tasks')
  expect(writes[0].payload).toMatchObject({
    workflow:'research_cognition',region:'USA',delay:1,universe:'TOP3000',
    dataset_id:'analyst10',maximum:24,lead:'deepseek-flash',executor:'codex-cli',
    allow_model_call:true,include_signal_patterns:true
  })
  expect(writes[0].payload.operation_id).toMatch(/^[0-9a-f]{32}$/)
})


test('task stop requires confirmation and original task generation',async({page})=>{
  const writes=await mockWorkbenchApi(page,{taskStopEnabled:true})
  await page.goto('/#/tasks')
  const link=page.getByRole('link',{name:'查看任务'})
  await expect(link).toHaveAttribute('href','#/tasks/'+'1'.repeat(32))
  await link.click()
  const button=page.getByRole('button',{name:'停止',exact:true})
  await expect(button).toBeEnabled()
  await button.click()
  await confirmModal(page,{accept:false})
  expect(writes).toHaveLength(0)
  await button.click()
  await confirmModal(page)
  await expect(page.locator('.notice[role="status"]')).toContainText('已提交停止请求，请核对任务状态。（运行中）')
  await expect(button).toHaveCount(0)
  expect(writes).toEqual([expect.objectContaining({path:'/api/tasks',payload:{action:'stop',task_id:'1'.repeat(32),launch_id:'2'.repeat(32),revision:'3'.repeat(64)}})])
})

test('candidate selection spans pages and comparison reloads exact IDs without full snapshots',async({page})=>{
  const writes=await mockWorkbenchApi(page,{candidateCount:25})
  await page.goto('/#/candidates')
  const panel=page.locator('.panel').filter({has:page.getByRole('heading',{name:'候选 Alpha 列表'})})
  await checkOption(panel.getByRole('checkbox',{name:'选择 AGENT-1 对比',exact:true}))
  await panel.getByRole('button',{name:'末页'}).click()
  await expect(panel.getByText('共 25 条 · 第 2/2 页')).toBeVisible()
  await checkOption(panel.getByRole('checkbox',{name:'选择 AGENT-5 对比',exact:true}))
  await page.getByRole('button',{name:'对比所选（2/4）'}).click()
  await expect(page.getByRole('columnheader',{name:'AGENT-1',exact:true})).toBeVisible()
  await expect(page.getByRole('columnheader',{name:'AGENT-5',exact:true})).toBeVisible()
  expect(writes.reads.some(row=>row.path==='/api/alpha-results'&&row.ids&&JSON.parse(row.ids).includes('AGENT-5'))).toBe(true)
  expect(writes.reads.some(row=>row.path==='/api/status'&&!row.view)).toBe(false)
  expect(writes.reads.some(row=>row.path==='/api/workbench-records')).toBe(false)
  expect(writes).toEqual([])
})
