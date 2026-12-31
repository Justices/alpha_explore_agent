import {test,expect} from '@playwright/test'
import {mockPage} from './mock-pages.js'
import {choose} from './controls.js'

const taskId='a'.repeat(32)
const study={
  task_id:taskId,task_kind:'prestudy',workflow:'regular',mode:'field_prestudy',status:'completed',run_status:'completed',launch_status:'exited',slots:1,
  task_scope:{region:'USA',delay:1,universe:'TOP3000',dataset_ids:['analyst48']},
  pending_groups:0, reserved_slots:null,
  updated_at:'2026-12-17T08:08:36.229766+00:00',contract_compatible:true
}
const slots={limit:8,available:5,managed_occupied:1,external_occupied:2,occupied:3,queued:0,
  queue_paused:false,reconciled:true,capacity_valid:true,last_capacity_check:{checked_at:study.updated_at}}
async function install(page,{tasks=[study],simulations=[],failed=false,capacity=slots}={}){
  const reads=[],writes=[]
  await page.route('**/api/**',async route=>{
    const request=route.request(),{pathname,searchParams:params}=new URL(request.url())
    if(request.method()!=='GET'){
      writes.push(pathname)
      return route.fulfill({status:403,json:{}})
    }
    reads.push({path:pathname,...Object.fromEntries(params)})
    let body={}
    if(pathname==='/api/credentials')body={pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true}
    if(pathname==='/api/tasks'){
      if(failed)return route.fulfill({status:503,json:{error:'任务暂不可读'}})
      body={...mockPage(tasks,params),slots:capacity}
    }
    if(pathname==='/api/slots')body=capacity
    if(pathname==='/api/tasks/'+taskId+'/detail')body={...study,available_actions:[],blocked_reason:'ACCOUNT_NOT_RECONCILED'}
    if(pathname==='/api/models')body={entries:[{id:'example-model'}]}
    if(pathname==='/api/simulation-results'){
      const ids=JSON.parse(params.get('ids')||'null')
      const matches=ids?simulations.filter(row=>ids.includes(row.id))
        :simulations.filter(row=>row.alpha_id.includes(params.get('q')||''))
      body={inventory_scope:'LOCAL_INTENT_EVIDENCE',
        ...mockPage(matches,params)}
    }
    return route.fulfill({json:body})
  })
  return {reads,writes}
}

test('overview uses one bounded task read, click through preserves task identity',async({page})=>{
  const tasks=Array.from({length:9},(_,i)=>({...study,task_id:i?String(i).repeat(32):taskId,
    task_scope:{...study.task_scope,dataset_ids:[i?'other-'+i:'analyst48']}}))
  const {reads,writes}=await install(page,{tasks,capacity:{...slots,queue_paused:true,available:0}})
  await page.goto('/#/overview')
  await expect(page.getByText('全部任务（9）')).toBeVisible()
  await expect(page.getByRole('link',{name:/字段预研.*已完成/})).toHaveCount(5)
  await expect(page.getByText('已暂停')).toBeVisible()
  await expect(page.locator('.capacity-summary .amount')).toHaveText('0 / 8')
  await expect(page.locator('main')).not.toContainText(taskId)
  expect(reads.map(r=>r.path).sort()).toEqual(['/api/credentials','/api/tasks'])
  expect(reads.find(r=>r.path==='/api/tasks')).toMatchObject({view:'summary',page_size:'5'})
  await page.getByRole('link',{name:/analyst48/}).click()
  await expect(page.getByRole('heading',{name:'任务详情',level:1})).toBeVisible()
  await expect(page.getByText('已完成',{exact:true})).toBeVisible()
  await expect(page.getByText('USA / D1 / TOP3000',{exact:false})).toBeVisible()
  await expect(page.getByText(/账号状态尚未核对/)).toBeVisible()
  await expect(page.getByText(/本次执行已关闭/)).toBeVisible()
  await expect(page.locator('main pre:visible')).toHaveCount(0)
  expect(reads.filter(r=>r.path.endsWith('/detail'))).toHaveLength(1)
  expect(reads.some(r=>r.path==='/api/prestudy-results')).toBe(false)
  await page.getByRole('navigation',{name:'任务视图切换'}).getByRole('link',{name:'任务配置',exact:true}).click()
  await page.getByText('任务编号与原始状态').click()
  await expect(page.locator('main pre:visible')).toContainText(taskId)
  expect(writes).toEqual([])
})

test('an empty overview offers a next step and loads system details only on request',async({page})=>{
  await page.setViewportSize({width:375,height:760})
  const {reads,writes}=await install(page,{tasks:[]})
  await page.goto('/#/overview')
  await expect(page.getByText(/还没有任务/)).toBeVisible()
  await expect(page.getByRole('link',{name:/新建研究/})).toBeVisible()
  const summary=page.locator('.capacity-summary')
  await expect(summary.locator('.amount')).toHaveText('5 / 8')
  await expect(summary.locator('dd')).toHaveText(['1','2','0','未暂停'])
  const overview=await summary.innerText()
  await page.getByRole('link',{name:'管理队列'}).click()
  await expect(page.getByRole('button',{name:'刷新队列'})).toBeVisible()
  await expect(summary).toHaveText(overview,{useInnerText:true})
  await expect(page.getByText(/BRAIN 确认其他客户端|组状态未知/)).toHaveCount(0)
  expect(reads.some(r=>r.path==='/api/models'||r.path==='/api/launch')).toBe(false)
  await page.getByText('已注册的模型与 Agent').click()
  await expect(page.getByText('example-model')).toBeVisible()
  expect(reads.filter(r=>r.path==='/api/models')).toHaveLength(1)
  expect(writes).toEqual([])
})

test('invalid capacity does not imply empty slots or a zero external count',async({page})=>{
  await install(page,{capacity:{...slots,available:null,occupied:null,external_occupied:null,capacity_valid:false}})
  await page.goto('/#/overview')
  const summary=page.locator('.capacity-summary')
  await expect(summary.locator('.amount')).toHaveText('未知 / 8')
  await expect(summary.locator('dd')).toHaveText(['1','未知','0','未暂停'])
  await expect(page.getByRole('alert')).toContainText('账号容量依据异常')
})

test('narrow task list keeps range, pending work and action in view',async({page})=>{
  await page.setViewportSize({width:375,height:780})
  await install(page,{tasks:[{...study,pending_groups:1,status:'failed',run_status:'failed'}]})
  await page.goto('/#/tasks')
  await expect(page.getByText('analyst48')).toBeVisible()
  await expect(page.getByText('失败',{exact:true})).toBeVisible()
  await expect(page.getByText('平台待核对 1 组')).toBeVisible()
  const link=page.getByRole('link',{name:'查看任务'})
  await expect(link).toHaveAttribute('href','#/tasks/'+taskId)
  expect(await link.evaluate(el=>el.getBoundingClientRect().right<=document.documentElement.clientWidth)).toBe(true)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true)
})

test('read failures never masquerade as zero tasks or a running queue',async({page})=>{
  await install(page,{failed:true})
  await page.goto('/#/overview')
  await expect(page.getByRole('alert')).toContainText('任务暂不可读')
  await expect(page.getByText(/还没有任务|未暂停|全部任务（0）/)).toHaveCount(0)
})

test('paging, keyboard search and resizing each request one page and preserve comparison choices',async({page})=>{
  const simulations=Array.from({length:41},(_,i)=>({
    id:i.toString(16).padStart(64,'0'),alpha_id:'alpha'+i,status:'READ_BACK',
    evidence_status:'VERIFIED_LOCAL_READBACK',workflow:'regular'
  }))
  const {reads,writes}=await install(page,{simulations})
  const requests=()=>reads.filter(r=>r.path==='/api/simulation-results').map(r=>[r.page,r.page_size,r.q])
  await page.goto('/#/results/simulations')
  await expect(page.getByText('共 41 条 · 第 1/3 页')).toBeVisible()
  await page.getByRole('checkbox',{name:'选择 alpha0 对比'}).press('Space')
  await page.getByRole('navigation',{name:'翻页'}).getByText('2',{exact:true}).click()
  await expect(page.getByText('共 41 条 · 第 2/3 页')).toBeVisible()
  await page.getByRole('checkbox',{name:'选择 alpha20 对比'}).press('Space')
  await expect(page.getByRole('link',{name:'对比所选 2/4'})).toBeVisible()
  await choose(page,'每页','50')
  await expect(page.getByText('共 41 条 · 第 1/1 页')).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'选择 alpha0 对比'})).toBeChecked()
  await expect(page.getByRole('checkbox',{name:'选择 alpha20 对比'})).toBeChecked()
  const search=page.getByRole('searchbox',{name:'搜索'})
  await search.fill('alpha20')
  expect(requests()).toEqual([['1','20',''],['2','20',''],['1','50','']])
  await search.press('Enter')
  await expect(page.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await expect(page.getByRole('navigation',{name:'翻页'})).toHaveCount(0)
  await expect(page.getByRole('link',{name:'对比所选 2/4'})).toBeVisible()
  expect(requests()).toEqual([['1','20',''],['2','20',''],['1','50',''],['1','50','alpha20']])
  expect(writes).toEqual([])
})

test('only verified receipts enter a comparison, without fetching an unrelated page',async({page})=>{
  const verified={id:'1'.repeat(64),alpha_id:'alpha1',batch_id:'batch123',status:'READ_BACK',
    evidence_status:'VERIFIED_LOCAL_READBACK',metrics:{sharpe:0},workflow:'regular'}
  const simulations=[verified,{...verified,id:'2'.repeat(64),evidence_status:'READBACK_UNVERIFIED',metrics:{sharpe:99}}]
  const {reads,writes}=await install(page,{simulations})
  await page.goto('/#/results/simulations')
  const table=page.getByRole('table',{name:'回测成果'})
  await expect(table.getByText('读回未核验')).toBeVisible()
  await expect(table.getByRole('checkbox')).toHaveCount(1)
  await expect(table.getByText('0',{exact:true})).toBeVisible()
  await expect(table.getByText('99',{exact:true})).toHaveCount(0)
  await expect(page.getByRole('button',{name:'末页'})).toHaveCount(0)
  await table.getByRole('checkbox').press('Space')
  await expect(table.getByRole('checkbox')).toBeChecked()
  await page.getByRole('link',{name:'对比所选 1/4'}).click()
  await expect(page.getByRole('columnheader',{name:/alpha1/})).toBeVisible()
  await expect(page.getByText('策略 SHA')).toHaveCount(0)
  const requests=reads.filter(r=>r.path==='/api/simulation-results')
  expect(requests).toHaveLength(2)
  expect(JSON.parse(requests[1].ids)).toEqual([verified.id])
  await page.getByRole('button',{name:'添加或更换 Alpha'}).click()
  await expect(page.getByRole('searchbox')).toBeVisible()
  expect(writes).toEqual([])
})
