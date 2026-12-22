import { test, expect } from '@playwright/test'

async function readRecords(page){
  return page.evaluate(async()=>{
    const response=await fetch('/api/workbench-records')
    return {status:response.status,etag:response.headers.get('ETag'),body:await response.json()}
  })
}
async function createRegularCase(page,name){
  await page.getByRole('button',{name:'新建手工任务'}).click()
  await page.getByLabel('任务名称').fill(name)
  await page.getByLabel('Region').fill('USA')
  return page.getByRole('button',{name:'保存手工任务'})
}
const recordPost=request=>request.url().endsWith('/api/workbench-records')&&request.method()==='POST'

test('Python static routes serve overview, task and result chunks including Vue helpers',async({page})=>{
  const errors=[]
  page.on('pageerror',error=>errors.push(error.message))
  page.on('response',res=>{
    if(new URL(res.url()).pathname.startsWith('/assets/') && !res.ok())errors.push(res.url())
  })
  await page.goto('/#/overview')
  await expect(page.getByRole('heading',{name:'最近创建的任务'})).toBeVisible()
  await page.getByRole('link',{name:'Alpha 研究',exact:true}).click()
  await expect(page.getByRole('heading',{name:'任务列表'})).toBeVisible()
  await page.getByRole('link',{name:'研究成果',exact:true}).click()
  await expect(page.getByRole('heading',{name:'回测记录'})).toBeVisible()
  expect(errors).toEqual([])
})

test('real Python Workbench HTTP serves Vue and enforces ETag CAS across browser sessions',async({page,context})=>{
  const pageErrors=[]
  page.on('pageerror',error=>pageErrors.push(error.message))
  const second=await context.newPage()
  second.on('pageerror',error=>pageErrors.push(error.message))

  await page.goto('/vue/#/records')
  const canonicalUrl=new URL(page.url())
  expect(canonicalUrl.pathname).toBe('/')
  expect(canonicalUrl.hash).toBe('#/records')
  await second.goto('/#/records')
  await expect(page.locator('main h1')).toHaveText('人工研究记录')
  await expect(page.getByRole('button',{name:'新建手工任务'})).toBeEnabled()
  await expect(second.getByRole('button',{name:'新建手工任务'})).toBeEnabled()
  await expect(page.getByText('BRAIN 凭证未配置')).toBeVisible()

  const [firstSnapshot,secondSnapshot]=await Promise.all([readRecords(page),readRecords(second)])
  expect(firstSnapshot.status).toBe(200)
  expect(firstSnapshot.etag).toMatch(/^"[0-9a-f]{64}"$/)
  expect(firstSnapshot.body).toMatchObject({version:1,alphas:[]})
  expect(Array.isArray(firstSnapshot.body.cases)).toBe(true)
  expect(secondSnapshot.etag).toBe(firstSnapshot.etag)
  expect(secondSnapshot.body).toEqual(firstSnapshot.body)
  const baselineCaseNames=firstSnapshot.body.cases.map(row=>row.name)
  const initialRevision=firstSnapshot.etag
  const uniqueSuffix=Date.now().toString()

  const noPrecondition=await page.evaluate(async()=>{
    const response=await fetch('/api/workbench-records',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({version:1,cases:[],alphas:[]})})
    return {status:response.status,body:await response.json()}
  })
  expect(noPrecondition.status).toBe(428)

  const staleName='Stale Writer '+uniqueSuffix
  const staleSave=await createRegularCase(second,staleName)

  const firstRequestPromise=page.waitForRequest(recordPost)
  const firstResponsePromise=page.waitForResponse(response=>recordPost(response.request()))
  const firstName='CAS Winner '+uniqueSuffix
  const firstSave=await createRegularCase(page,firstName)
  await firstSave.click()
  const firstRequest=await firstRequestPromise
  const firstResponse=await firstResponsePromise
  expect(firstRequest.headers()['if-match']).toBe(initialRevision)
  expect(firstResponse.status()).toBe(200)
  const nextRevision=firstResponse.headers()['etag']
  expect(nextRevision).toMatch(/^"[0-9a-f]{64}"$/)
  expect(nextRevision).not.toBe(initialRevision)
  await expect(page.locator('.notice[role="status"]')).toContainText('服务端原子保存成功')

  const staleRequestPromise=second.waitForRequest(recordPost)
  const staleResponsePromise=second.waitForResponse(response=>recordPost(response.request()))
  await staleSave.click()
  const staleRequest=await staleRequestPromise
  const staleResponse=await staleResponsePromise
  expect(staleRequest.headers()['if-match']).toBe(initialRevision)
  expect(staleResponse.status()).toBe(412)
  await expect(second.getByRole('alert'))
    .toContainText('研究记录已被其他窗口修改')
  await expect(second.getByRole('button',{name:'保存手工任务'})).toHaveCount(0)

  const persisted=await readRecords(page)
  expect(persisted.etag).toBe(nextRevision)
  expect(persisted.body.cases.map(row=>row.name)).toEqual([...baselineCaseNames,firstName])
  expect(persisted.body.cases.some(row=>row.name===staleName)).toBe(false)
  expect(pageErrors).toEqual([])
})

test('a Campaign ID alone cannot authorize a task change', async ({ page, baseURL }) => {
  const { items } = await (await page.request.get('/api/tasks')).json()
  const task = items.find(row => row.task_name === 'disposable_fixture')
  expect(task.campaign_id).toBeTruthy()
  for (const [action, status] of [['delete', 400], ['adopt', 401]]) {
    const result = await page.request.post('/api/research', {
      headers: { Origin: baseURL },
      data: { action, id: task.campaign_id },
    })
    expect(result.status()).toBe(status)
    const current = await (await page.request.get('/api/tasks/' + task.task_id + '/detail')).json()
    expect(current.task_id).toBe(task.task_id)
    expect(current.action_revision).toBe(task.action_revision)
    expect(current.status).toBe(task.status)
  }
})

test('the Python task list can remove an acknowledged temporary Campaign without credentials',async({page})=>{
  const tasks=await (await page.request.get('/api/tasks')).json()
  const campaign=tasks.items.find(row=>row.task_name==='disposable_fixture')
  expect(campaign).toMatchObject({workflow:'regular',status:'unresolved',launch_status:'exited'})
  const id=campaign.task_id
  await page.goto('/#/tasks')
  await expect(page.getByText('disposable_fixture')).toBeVisible()
  await page.locator('a[href="#/tasks/'+id+'"]').click()
  await expect(page.getByRole('region',{name:'任务状态'})).toContainText('disposable_fixture')
  await page.getByRole('button',{name:'修改任务名称'}).click()
  const editor=page.getByRole('dialog',{name:'修改任务名称'})
  await editor.getByRole('textbox').fill('本地验证任务')
  await editor.getByRole('button',{name:'保存名称'}).click()
  await expect(page.getByText('本地验证任务',{exact:true})).toBeVisible()
  await page.reload()
  await expect(page.getByText('本地验证任务',{exact:true})).toBeVisible()
  await page.goto('/#/tasks')
  await page.getByLabel('搜索').fill('本地验证')
  await page.getByRole('button',{name:'查询',exact:true}).click()
  await expect(page.getByText('本地验证任务',{exact:true})).toBeVisible()
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await expect(dialog.getByText(id,{exact:true})).toBeVisible()
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  const submitted=page.waitForResponse(response=>new URL(response.url()).pathname==='/api/tasks' &&
    response.request().method()==='POST')
  await dialog.getByRole('button',{name:'确认删除'}).click()
  const response=await submitted
  expect(response.status()).toBe(200)
  expect(await response.json()).toMatchObject({deleted:true,task_id:id,cleanup:'completed'})
  await expect(page.getByText('任务已删除。')).toBeVisible()
  await expect(page.getByText('没有匹配的任务。',{exact:false})).toBeVisible()
  await expect(page.getByRole('button',{name:'删除任务',exact:true})).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('待执行预检')).toBeVisible()
  await expect(page.getByText('本地验证任务',{exact:true})).toHaveCount(0)
  expect((await page.request.get('/api/tasks/'+id+'/detail')).status()).toBe(404)
})

test('the Python task detail deletes a queued plan without credentials or a Campaign',async({page})=>{
  const tasks=await (await page.request.get('/api/tasks')).json()
  const queued=tasks.items.find(row=>row.task_name==='待执行预检')
  expect(queued).toMatchObject({workflow:'super',status:'queued'})
  const id=queued.task_id
  await page.goto('/#/tasks/'+id)
  await expect(page.getByText('BRAIN 凭证未配置')).toBeVisible()
  const remove=page.getByRole('button',{name:'删除任务',exact:true})
  await remove.click()
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await expect(dialog).toContainText('待执行预检')
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  await dialog.getByRole('button',{name:'取消'}).click()
  await expect(dialog).toHaveCount(0)
  await remove.click()
  const submitted=page.waitForResponse(response=>new URL(response.url()).pathname==='/api/tasks' &&
    response.request().method()==='POST')
  await dialog.getByRole('button',{name:'确认删除'}).click()
  const response=await submitted
  expect(response.status()).toBe(200)
  expect(await response.json()).toMatchObject({task_id:id,deleted:true,cleanup:'completed'})
  await expect(page).toHaveURL(/#\/tasks$/)
  await expect(page.getByText('待执行预检')).toHaveCount(0)
  expect((await page.request.get('/api/tasks/'+id+'/detail')).status()).toBe(404)
})
