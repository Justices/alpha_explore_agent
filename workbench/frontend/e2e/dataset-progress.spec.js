import {test, expect} from '@playwright/test'
import {mockPage} from './mock-pages.js'

const id='a'.repeat(32), campaign='b'.repeat(32)
async function install(page) {
  const task={task_id:id, task_name:'港股风险因子研究', workflow:'regular', task_kind:'alpha', mode:'campaign',
    campaign_id:campaign,subtasks_count:2,status:'running',run_status:'running',launch_status:'running',
    task_scope:{dataset_ids:['risk59','risk60'],region:'HKG',delay:1},
    slots:3, reserved_slots:3, pending_groups:2, available_actions:[],
    expression_queue:{published_groups:11,published_expressions:38,read_back:6,submitted:2,waiting:3,waiting_expressions:7}}
  const datasets=[
    {subtask_id:'a',dataset_id:'risk59',status:'completed',expected_visits:2,attempt_limit:2},
    {subtask_id:'b',dataset_id:'long_dataset_name_that_needs_to_wrap_on_mobile_1234',status:'active',expected_visits:1,attempt_limit:null}
  ]
  const reads=[]
  let reject=false
  await page.route('**/api/**',async route=>{
    const {pathname:path,searchParams:params}=new URL(route.request().url())
    reads.push([route.request().method(),path])
    if(path.endsWith('/detail')){
      return reject ? route.fulfill({status:503,json:{error:'状态读取失败'}}) : route.fulfill({json:task})
    }
    if(path==='/api/campaign-detail'){
      expect(params.get('task_id')).toBe(id)
      expect(params.get('id')).toBe(campaign)
      expect(params.get('view')).toBe('subtasks')
      const pageData=mockPage(datasets.filter(item=>item.dataset_id.includes(params.get('q')||'')),params)
      return route.fulfill({json:{...pageData,campaign_id:campaign,task_id:id,view:'subtasks'}})
    }
    return route.fulfill({json:{configured:true,authenticated:true,pending_scope:'fixture',workspace_revision:'local'}})
  })
  await page.goto('/#/tasks/'+id)
  await expect(page.getByText(/Dataset 进度 · 2/)).toBeVisible()
  return {task,reads,fail:()=>{reject=true}}
}

test('group counts, current reservation and outstanding platform requests are separate facts',async({page})=>{
  const {task,reads,fail}=await install(page)
  const totals=page.getByLabel('生产队列')
  await expect(totals.locator('dd')).toHaveText(['38','7','6 / 11'])
  await expect(page.getByText(/已分配 3 槽/)).toBeVisible()
  await expect(page.getByText(/平台待核对 2 组/)).toBeVisible()
  expect(reads.some(([,path])=>path==='/api/campaign-detail')).toBe(false)
  Object.assign(task,{status:'unresolved',run_status:'unresolved',launch_status:'exited',reserved_slots:null})
  await page.getByRole('button',{name:'刷新任务'}).click()
  await expect(page.getByText(/本次执行已关闭/)).toBeVisible()
  await expect(page.getByText(/平台待核对 2 组/)).toBeVisible()
  await expect(page.locator('main')).not.toContainText('空闲')
  fail()
  await page.getByRole('button',{name:'刷新任务'}).click()
  await expect(page.getByText(/显示上次读取的快照/)).toBeVisible()
  await expect(totals.locator('dd')).toHaveText(['38','7','6 / 11'])
  expect(reads.every(([method,path])=>method==='GET' &&
    (path.endsWith('/detail') || path.endsWith('/credentials')))).toBeTruthy()
})

test('mobile dataset progress reads scoped subtasks on demand and supports server keyboard search',async({page})=>{
  await page.setViewportSize({width:375,height:812})
  const {task}=await install(page)
  task.reserved_slots=null
  await page.getByRole('button',{name:'刷新任务'}).click()
  await expect(page.getByText(/分配待核对/)).toBeVisible()
  await page.getByText(/Dataset 进度 · 2/).click()
  const rows=page.getByRole('table',{name:'各 Dataset 执行进度'}).locator('tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('已完成')
  await expect(rows.nth(1)).toContainText('—')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
  const search=page.getByRole('searchbox',{name:'搜索'})
  await search.fill('long_dataset')
  await search.press('Enter')
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('long_dataset')
  await search.fill('zzzz')
  await search.press('Enter')
  await expect(page.getByText('没有匹配的数据集。')).toBeVisible()
  await search.fill('')
  await search.press('Enter')
  await expect(rows).toHaveCount(2)
  await page.keyboard.press('Tab')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
})
