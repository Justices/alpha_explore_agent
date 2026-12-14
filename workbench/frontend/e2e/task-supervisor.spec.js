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

async function installTaskApi(page) {
  const writes = []
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET') {
      let body = {}
      if (path === '/api/status') body = {}
      else if (path === '/api/workbench-records') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          headers: { ETag: '"' + 'a'.repeat(64) + '"' },
          body: JSON.stringify({ version: 1, cases: [], alphas: [] })
        })
      } else if (path === '/api/launches') body = { items: [] }
      else if (path === '/api/credentials') body = { configured: true, authenticated: true }
      else if (path === '/api/tasks') body = {
        items: [task],
        scheduler: { reserved: 0, limit: 8, effective_available: 8 },
        platform: { pending: 0 }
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
  await page.goto('/#/research')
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
  await page.goto('/#/research')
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
  await page.goto('/#/research')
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
