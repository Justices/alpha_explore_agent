import {test, expect} from '@playwright/test'

const id = 'a'.repeat(32)
function snapshot() {
  return {
    task_id:id, task_name:'港股风险因子研究', workflow:'regular', task_kind:'alpha', status:'running',
    task_scope:{dataset_ids:['risk59','risk60','risk68','risk70','risk71','risk72','risk88'],region:'HKG',delay:1},
    slots:3, reserved_slots:3, pending_simulations:2, available_actions:[],
    slot_activity:[
      {number:1, state:'submitted', kind:'production', dataset_id:'risk60', expressions:3},
      {number:2, state:'submitted', kind:'production', dataset_id:'risk68', expressions:6},
      {number:3, state:'idle', expressions:0},
    ],
    expression_queue:{
      published_groups:11, published_expressions:38, read_back:6, submitted:2, waiting:3, waiting_expressions:7,
      datasets:[
        ['risk59','blocked',16,16,0,0],['risk60','submitted',5,5,10,4],['risk68','submitted',32,32,12,3],
        ['risk70','analyzing',38,98,0,0],['risk71','scheduled',null,null,0,0],
        ['risk72','read_back',12,12,16,0],['risk88','generating',76,76,0,0],
      ].map(([dataset_id,stage,analyzed_fields,total_fields,published_expressions,waiting_expressions])=>
        ({dataset_id,stage,analyzed_fields,total_fields,published_expressions,waiting_expressions,
          universe:total_fields?'TOP500':null}))
    }
  }
}

async function install(page, task) {
  const reads=[]
  let reject=false
  await page.route('**/api/**', async route=>{
    const path=new URL(route.request().url()).pathname
    reads.push([route.request().method(),path])
    if(path.endsWith('/detail')){
      return reject ? route.fulfill({status:503,json:{error:'状态读取失败'}}) : route.fulfill({json:task})
    }
    return route.fulfill({json:{configured:true,authenticated:true}})
  })
  await page.goto('/#/tasks/'+id)
  await expect(page.getByRole('heading',{name:'Dataset 进度'})).toBeVisible()
  return {reads, fail:()=>{reject=true}}
}

test('progress shows expression counts, live field rows and individual slots from one task read',async({page})=>{
  const task=snapshot()
  const api=await install(page,task)
  const totals=page.getByLabel('生产队列')
  await expect(totals.locator('dd')).toHaveText(['38 条','7 条','9 条','6 / 11'])
  const slots=page.getByRole('region',{name:'回测槽位'})
  await expect(slots.locator('li')).toHaveCount(3)
  await expect(slots.locator('li').nth(0)).toContainText('risk60')
  await expect(slots.locator('li').nth(0)).toContainText('3 条')
  await expect(slots.locator('li').nth(1)).toContainText('6 条')
  await expect(slots.locator('li').nth(2)).toContainText('空闲')
  const rows=page.getByRole('table',{name:'各 Dataset 执行进度'}).locator('tbody tr')
  await expect(rows).toHaveCount(7)
  await expect(rows.nth(3)).toContainText('38 / 98')
  await expect(rows.nth(1).locator('.amount')).toHaveText([/10$/, /4$/])
  await expect(rows.nth(4)).toContainText('待调度')
  task.expression_queue.datasets[3].analyzed_fields=42
  task.slot_activity[0].state='unconfirmed'
  task.expression_queue.incomplete=true
  await expect(rows.nth(3)).toContainText('42 / 98',{timeout:7000})
  await expect(slots.locator('li').first()).toContainText('待核对')
  await expect(totals.locator('dd').nth(2)).toHaveText('—')
  await expect(page.getByText(/部分记录无法核对/)).toBeVisible()
  api.fail()
  await page.getByRole('button',{name:'刷新任务'}).click()
  await expect(page.getByText(/显示上次读取的快照/)).toBeVisible()
  await expect(rows.nth(3)).toContainText('42 / 98')
  expect(api.reads.every(([method,path])=>method==='GET' &&
    (path.endsWith('/detail') || path.endsWith('/credentials')))).toBeTruthy()
})

test('mobile progress fits narrow screens, keyboard filter, unknown progress and no data',async({page})=>{
  const task=snapshot()
  task.expression_queue.datasets.push(
    {dataset_id:'long_dataset_name_that_needs_to_wrap_on_mobile_1234',stage:'unknown',total_fields:null},
    {dataset_id:'missing_data',stage:'unknown',total_fields:55})
  task.slot_activity[1]={number:2,state:'unavailable'}
  await page.setViewportSize({width:375,height:812})
  await install(page,task)
  await expect(page.getByText('暂无观测')).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
  const search=page.getByRole('textbox',{name:'搜索 Dataset'})
  await search.focus()
  await page.keyboard.type('missing')
  const rows=page.locator('.dataset-progress tbody tr')
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('— / 55')
  await expect(rows.locator('[role="progressbar"]')).toHaveCount(0)
  await search.fill('zzzz')
  await expect(page.getByText('没有匹配的 Dataset')).toBeVisible()
  await search.fill('')
  await expect(rows).toHaveCount(9)
  await page.keyboard.press('Tab')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
})
