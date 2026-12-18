import { test, expect } from '@playwright/test'
import { mockPage } from './mock-pages.js'

const taskId = 'a'.repeat(32), campaignId = 'b'.repeat(32)
const launch = 'c'.repeat(32), revision = 'd'.repeat(64), token = 'e'.repeat(64)
const pending = { dataset_id: 'mmp_nlp_sentiment', task: 'attribute_results', call_id: 'f'.repeat(32),
  status: 'IN_FLIGHT', response_present: false, started_at: '2026-12-18T10:17:43+08:00' }
const task = { task_id: taskId, workflow: 'regular', task_kind: 'alpha', status: 'exited',
  action_launch_id: launch, action_revision: revision, available_actions: ['attribute', 'resume'],
  action_tokens: {attribute: token}, models: {lead:'lead', executor:'executor'},
  contract_compatible: true, slots: 1, reserved_slots: 0, pending_simulations: 0,
  model_preflight: {pending:[pending], attribution_pending:2, attribution_ready:1} }

async function install(page) {
  const writes = []
  const counts = {dataset_id:'ai_news_scores', target_fields:200, selected_anchors:8, unselected_anchors:192,
    admitted_families:5, rejected_families:3, published_expressions:11, readback_alpha_count:11}
  const row = {...task}
  await page.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url())
    const path = url.pathname
    let body = {}
    if (request.method() !== 'GET') {
      writes.push({path, payload:request.postDataJSON()})
      row.available_actions = []
      row.model_preflight = {...row.model_preflight, attribution_ready:0, attribution_pending:1}
      body = {status:'recovering'}
    } else if (path === '/api/credentials') body = {configured:true, authenticated:true}
    else if (path.endsWith('/detail')) body = row
    else if (path === '/api/campaigns') body = mockPage([{task_id:taskId, campaign_id:campaignId,
      status:'unresolved', has_summary:true}], url.searchParams)
    else if (path === '/api/research-summary') body = {
      dataset_funnels:[counts], research_funnel_totals:{attempt_count:2, observed_attempt_count:2,
        missing_attempt_count:0, failure_counts:{static_rejected:3}, counts},
      research_attempts:[], research_attempts_page:mockPage([],url.searchParams)
    }
    await route.fulfill({json:body})
  })
  return writes
}

test('inspect unresolved calls before an explicit, versioned attribution-only action', async ({page}) => {
  const writes = await install(page)
  await page.setViewportSize({width:390,height:844})
  await page.goto('/#/tasks/' + taskId)
  const panel = page.getByRole('region', {name:'恢复前检查'})
  await expect(panel).toContainText(pending.dataset_id)
  await expect(panel).toContainText('缺少原响应，禁止重发')
  await expect(panel).toContainText(pending.call_id)
  await expect(panel).toContainText('可单独恢复 1 批')
  const button = page.getByRole('button',{name:'仅恢复归因'})
  page.once('dialog', dialog => dialog.dismiss())
  await button.click()
  expect(writes).toHaveLength(0)
  page.once('dialog', async dialog => {
    expect(dialog.message()).toContain('不会发起回测或优化')
    await dialog.accept()
  })
  await button.press('Enter')
  await expect(panel).toContainText('可单独恢复 0 批')
  await expect(button).toHaveCount(0)
  expect(writes).toEqual([{path:'/api/tasks',payload:{action:'attribute', task_id:taskId,
    launch_id:launch, revision, action_token:token}}])
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('review expression counts per Dataset and rejection reasons', async ({page}) => {
  const writes = await install(page)
  await page.goto('/#/tasks/' + taskId + '/results')
  await page.getByRole('button',{name:'查看复盘'}).click()
  const panel = page.getByRole('region',{name:'研究漏斗与尝试记录'})
  await expect(panel).toContainText('192 个字段次未被选作假设起点')
  const table = panel.getByRole('table',{name:'各数据集表达式生成与回测'})
  await expect(table.locator('tbody td')).toHaveText(['ai_news_scores','200','8','192','5 / 3','11','11'])
  await panel.getByText('查看失败分类').click()
  await expect(panel).toContainText('静态校验未通过 · 3')
  expect(writes).toHaveLength(0)
})
