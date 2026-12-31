import { test, expect } from '@playwright/test'
import { confirmModal } from './controls.js'
import { mockPage } from './mock-pages.js'

const taskId = 'a'.repeat(32), campaignId = 'b'.repeat(32)
const launch = 'c'.repeat(32), revision = 'd'.repeat(64)
const task = { task_id: taskId, workflow: 'regular', mode:'campaign', task_kind: 'alpha', status: 'unresolved',
  action_launch_id: launch, action_revision: revision, available_actions: ['attribute', 'resume'],
  launch_status:'exited', run_status:'unresolved', campaign_id:campaignId,
  contract_compatible: true, slots: 1, reserved_slots: null, pending_groups: 0,
  model_usage:{calls:3,in_flight:1,unknown:1,failed:0,incomplete_usage:2} }

async function install(page) {
  const writes = []
  const row = {...task}
  const attempts = [null,'pending','partial','complete','unresolved'].map((attribution,i)=>({
    attempt:i+1,batch_id:'batch-'+i,dataset_id:'ai_news_scores',attribution,attempt_status:'completed',
    generation_outcome:i ? 'admitted_families' : 'no_selected_hypothesis',published_expressions:i ? 11 : 0
  }))
  await page.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url())
    const path = url.pathname
    let body = {}
    if (request.method() !== 'GET') {
      writes.push({path, payload:request.postDataJSON()})
      row.available_actions = []
      row.model_usage = {...row.model_usage, in_flight:0}
      body = {task_id:taskId,accepted:true,status:'queued',action_id:request.postDataJSON().action_id,accepted_launch_id:'e'.repeat(32)}
    } else if (path === '/api/credentials') body = {pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true, authenticated:true}
    else if (path.endsWith('/detail')) body = row
    else if (path === '/api/campaigns') body = mockPage([{task_id:taskId, campaign_id:campaignId,
      status:'unresolved', has_summary:true}], url.searchParams)
    else if (path === '/api/research-summary') body = {
      campaign_id:campaignId, task_id:taskId,
      research_attempts:attempts, research_attempts_page:mockPage(attempts,url.searchParams),
      dataset_reviews:[],dataset_reviews_page:mockPage([],url.searchParams)
    }
    await route.fulfill({json:body})
  })
  return writes
}

test('inspect unresolved calls before an explicit, versioned attribution-only action', async ({page}) => {
  const writes = await install(page)
  await page.setViewportSize({width:390,height:844})
  await page.goto('/#/tasks/' + taskId)
  const panel = page.getByRole('region', {name:'待核对事项'})
  await expect(panel).toContainText('1 次模型调用结果未知')
  await expect(panel).toContainText('1 次模型调用在途')
  await expect(panel).not.toContainText('可单独恢复')
  const button = page.getByRole('button',{name:'仅恢复归因'})
  await button.click()
  await confirmModal(page,{accept:false})
  expect(writes).toHaveLength(0)
  await button.press('Enter')
  await confirmModal(page,{assert:async dialog=>{
    await expect(dialog).toContainText('不会发起回测或优化')
  }})
  await expect(button).toHaveCount(0)
  await expect(panel).not.toContainText('模型调用在途')
  await expect(panel).toContainText('结果未知')
  await expect(page.getByText(/服务端已受理仅恢复归因/)).toBeVisible()
  expect(writes).toEqual([{path:'/api/tasks',payload:{action:'attribute', task_id:taskId,
    launch_id:launch, revision, action_id:expect.stringMatching(/^[a-f0-9]{32}$/),target:null}}])
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('review expression counts per Dataset and rejection reasons', async ({page}) => {
  const writes = await install(page)
  await page.goto('/#/tasks/' + taskId + '/results')
  await page.getByRole('button',{name:'查看复盘'}).click()
  const panel = page.getByRole('region',{name:'研究漏斗与尝试记录'})
  await expect(panel).toContainText('共 5 次尝试，0 份 Dataset 复盘')
  const table = panel.getByRole('table',{name:'研究批次与归因'})
  await expect(table.locator('tbody tr')).toHaveCount(5)
  await expect(table.locator('tbody tr').first()).toContainText('未选择有依据的假设')
  await expect(table.locator('tbody tr').first().locator('td').last()).toHaveText('0')
  await expect(table.locator('tbody tr').last().locator('td').last()).toHaveText('11')
  const states=['无归因记录','待归因','部分完成','已完成','未决']
  for(const [index,state] of states.entries()){
    const attribution=table.locator('tbody tr').nth(index).getByRole('cell').nth(4)
    await expect(attribution).toBeVisible()
    await expect(attribution).toHaveText(state)
  }
  expect(writes).toHaveLength(0)
})

test('progress prioritizes readback and exceptions and hides empty telemetry',async({page})=>{
  await install(page)
  const record = {...task,task_name:'印度新闻研究', task_scope:{objective:'hidden objective',region:'IND',
    universe:'TOP500',delay:1,dataset:'a',dataset_ids:['a','b','c']},
    expression_queue:{published_groups:18,published_expressions:27,read_back:18,submitted:0,
      waiting:0,unresolved:0,qualification_pending:0},
    model_usage:null}
  await page.route('**/api/tasks/*/detail**',r=>r.fulfill({json:record}))
  await page.goto('/#/tasks/'+taskId)
  await expect(page.getByText('印度新闻研究')).toBeVisible()
  await expect(page.getByText(/a 等 3 个数据集/)).toBeVisible()
  await expect(page.getByText('18 / 18')).toBeVisible()
  await expect(page.getByText('27',{exact:true})).toBeVisible()
  await expect(page.locator('main')).not.toContainText('hidden objective')
  await expect(page.locator('main')).not.toContainText('模型用量')
  await expect(page.locator('main')).not.toContainText('待执行组')
  await expect(page.getByText(/本次执行已关闭/)).toBeVisible()
  record.expression_queue={...record.expression_queue,read_back:13,unresolved:2,submitted:3,qualification_pending:1}
  record.model_usage={calls:12,failed:1,reported_input:150,reported_output:null,incomplete_usage:1}
  await page.getByRole('button',{name:'刷新任务'}).click()
  await expect(page.getByText('13 / 18')).toBeVisible()
  await expect(page.getByText('未决 2 组')).toBeVisible()
  await expect(page.getByText('待资格核验 1 组')).toBeVisible()
  await page.getByText('模型用量 · 调用 12 次',{exact:true}).click()
  await expect(page.getByText('调用失败')).toBeVisible()
  await expect(page.getByText(/部分调用缺少用量记录/)).toBeVisible()
  await expect(page.getByText('已报告输出 Token')).toHaveCount(0)
  await expect(page.locator('main')).not.toContainText('HTTP 未知')
  await expect(page.getByRole('table',{name:'目录查询与网络请求'})).toHaveCount(0)
})
