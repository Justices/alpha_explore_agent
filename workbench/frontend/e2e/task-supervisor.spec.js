import {mockPage,mockDatasetPage} from './mock-pages.js'
import { test, expect } from '@playwright/test'

const task = {
  task_id: 'task-regular-001',
  workflow: 'regular',
  status: 'exited',
  contract_compatible: true,
  campaign_id: 'campaign-regular-001',
  outcome: {
    campaign_id: 'campaign-regular-001',
    simulation_intent_ref: '/evidence/simulation-intent.json'
  },
  models: { lead: 'deepseek-flash', executor: 'codex-cli' },
  reserved_slots: 0,
  slots: 1,
  pending_simulations: 0
}

async function installTaskApi(page, tasks = [task]) {
  const writes = []
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET') {
      let body = {}
      if (path === '/api/status') body = {}
      else if(path==='/api/campaigns')body={items:[]}
      else if (path === '/api/workbench-records') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          headers: { ETag: '"' + 'a'.repeat(64) + '"' },
          body: JSON.stringify({ version: 1, cases: [], alphas: [] })
        })
      } else if (path === '/api/launches') body = {items:[],total:0,page:1,page_size:Number(new URL(request.url()).searchParams.get('page_size')||20),total_pages:1}
      else if (path === '/api/credentials') body = { configured: true, authenticated: true }
      else if (path === '/api/tasks') body = {
        items: tasks,
        scheduler: { reserved: 0, limit: 8, effective_available: 8 },
        platform: { pending: 0 }
      }
      if((path==='/api/tasks'||path==='/api/campaigns')&&Array.isArray(body.items)){
        const params=new URL(request.url()).searchParams
        const needle=(params.get('q')||'').toLowerCase()
        const rows=body.items.filter(row=>['task_id','campaign_id','status','workflow'].some(k=>String(row[k]||'').toLowerCase().includes(needle)))
        const size=Number(params.get('page_size')||20),total=rows.length,total_pages=Math.max(1,Math.ceil(total/size))
        const current=Math.min(Number(params.get('page')||1),total_pages)
        body={...body,items:rows.slice((current-1)*size,current*size),total,page:current,page_size:size,total_pages}
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    }
    const payload = request.postDataJSON()
    writes.push({ path, payload })
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: payload.action === 'recover' ? 'RECOVERY_ACCEPTED' :
        payload.action === 'resume' ? 'RESUME_ACCEPTED' : 'DELETE_ACCEPTED' })
    })
  })
  return writes
}

test('regular recovery uses the original task and campaign evidence without resubmitting simulation', async ({ page }) => {
  const writes = await installTaskApi(page)
  page.on('dialog', async dialog => {
    if (dialog.type() === 'prompt') await dialog.accept('campaign-regular-001')
    else await dialog.accept()
  })
  await page.goto('/#/tasks')
  const row = page.locator('tr').filter({ hasText: 'task-regular-001' })
  await expect(row.getByRole('button', { name: '回执恢复' })).toBeVisible()
  await row.getByRole('button', { name: '回执恢复' }).click()
  await expect.poll(() => writes.length).toBe(1)
  expect(writes[0]).toEqual({
    path: '/api/tasks',
    payload: {
      action: 'recover',
      task_id: 'task-regular-001',
      workflow: 'regular',
      target: 'campaign-regular-001'
    }
  })
  await expect(page.locator('p.notice[role="status"]').filter({ hasText: 'RECOVERY_ACCEPTED' })).toContainText('RECOVERY_ACCEPTED')
})

test('regular campaign resume preserves the original model snapshot', async ({ page }) => {
  const writes = await installTaskApi(page)
  page.on('dialog', async dialog => { await dialog.accept() })
  await page.goto('/#/tasks')
  const row = page.locator('tr').filter({ hasText: 'task-regular-001' })
  await row.getByRole('button', { name: '续跑 Regular' }).click()
  await expect.poll(() => writes.length).toBe(1)
  expect(writes[0]).toEqual({
    path: '/api/research',
    payload: {
      action: 'resume',
      id: 'campaign-regular-001',
      task_id: 'task-regular-001',
      lead: 'deepseek-flash',
      executor: 'codex-cli'
    }
  })
  await expect(page.locator('p.notice[role="status"]').filter({ hasText: 'RESUME_ACCEPTED' })).toContainText('RESUME_ACCEPTED')
})

test('local campaign evidence deletion requires the exact campaign id', async ({ page }) => {
  const writes = await installTaskApi(page)
  page.on('dialog', async dialog => {
    if (dialog.type() === 'prompt') await dialog.accept('campaign-regular-001')
    else await dialog.accept()
  })
  await page.goto('/#/tasks')
  const row = page.locator('tr').filter({ hasText: 'task-regular-001' })
  await row.getByRole('button', { name: '删除本地证据' }).click()
  await expect.poll(() => writes.length).toBe(1)
  expect(writes[0]).toEqual({
    path: '/api/research',
    payload: {
      action: 'delete',
      id: 'campaign-regular-001',
      task_id: 'task-regular-001'
    }
  })
  await expect(page.locator('p.notice[role="status"]').filter({ hasText: 'DELETE_ACCEPTED' })).toContainText('DELETE_ACCEPTED')
})


test('cognition recovery follows the original exit, cancellation and result-status contract', async ({ page }) => {
  const rows = [
    {task_id:'task-cognition-cancelled',workflow:'research_cognition',status:'cancelled',contract_compatible:true,
      outcome:{exit_code:1,result_status:'FAILED'},models:{lead:'deepseek-flash',executor:'codex-cli'}},
    {task_id:'task-cognition-success',workflow:'data_cognition',status:'exited',contract_compatible:true,
      outcome:{exit_code:0,result_status:'COMPLETED'}},
    {task_id:'task-cognition-conflict',workflow:'research_cognition',status:'execution_unknown',contract_compatible:true,
      outcome:{exit_code:1,result_status:'CONFLICT'}},
    {task_id:'task-cognition-partial',workflow:'data_cognition',status:'cancelled',contract_compatible:true,
      outcome:{exit_code:1,result_status:'PARTIAL'}}
  ]
  const writes=await installTaskApi(page,rows)
  page.on('dialog',async dialog=>{await dialog.accept()})
  await page.goto('/#/tasks')
  const cancelled=page.locator('tr').filter({hasText:'task-cognition-cancelled'})
  await expect(cancelled.getByRole('button',{name:'恢复认知任务'})).toBeVisible()
  for(const id of ['task-cognition-success','task-cognition-conflict','task-cognition-partial']){
    const row=page.locator('tr').filter({hasText:id})
    await expect(row.getByRole('button',{name:'恢复认知任务'})).toHaveCount(0)
  }
  await cancelled.getByRole('button',{name:'恢复认知任务'}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{
    action:'recover',task_id:'task-cognition-cancelled',workflow:'research_cognition',target:'task-cognition-cancelled'
  }})
})


test('task list reads bounded server pages and searches the complete task inventory', async ({page})=>{
  const rows=Array.from({length:41},(_,i)=>({...task,task_id:'task-page-'+String(i).padStart(3,'0')}))
  await installTaskApi(page,rows)
  await page.goto('/#/tasks')
  const panel=page.locator('.panel').filter({has:page.getByRole('heading',{name:'任务监督器 / 公共槽位'})})
  await expect(panel.getByText('共 41 条 · 第 1/3 页')).toBeVisible()
  await panel.getByRole('button',{name:'末页'}).click()
  await expect(panel.getByText('共 41 条 · 第 3/3 页')).toBeVisible()
  await expect(panel.getByText('regular / task-page-040')).toBeVisible()
  await panel.getByLabel('搜索').fill('task-page-005')
  await panel.getByRole('button',{name:'查询'}).click()
  await expect(panel.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  await expect(panel.getByText('regular / task-page-005')).toBeVisible()
})
