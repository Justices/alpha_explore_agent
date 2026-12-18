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
  await expect(second.locator('.notice.error[role="alert"]'))
    .toContainText('研究记录已被其他窗口修改')
  await expect(second.getByRole('button',{name:'保存手工任务'})).toHaveCount(0)

  const persisted=await readRecords(page)
  expect(persisted.etag).toBe(nextRevision)
  expect(persisted.body.cases.map(row=>row.name)).toEqual([...baselineCaseNames,firstName])
  expect(persisted.body.cases.some(row=>row.name===staleName)).toBe(false)
  expect(pageErrors).toEqual([])
})
