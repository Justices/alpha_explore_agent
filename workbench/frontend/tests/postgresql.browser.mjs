// Run from the isolated Python fixture. No production URL or credentials.
import {chromium} from 'playwright'
import {strict as assert} from 'node:assert'
import {readFile} from 'node:fs/promises'
import {createHash} from 'node:crypto'

const origin = process.argv[2]
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
const browser = await chromium.launch()
const page = await browser.newPage({viewport:{width:1366,height:850}})
const errors = []
page.on('pageerror',e=>errors.push(e.message))
page.setDefaultTimeout(10000)
const button = name=>page.getByRole('button',{name,exact:true})
async function download(name) {
  const [file] = await Promise.all([page.waitForEvent('download'),button(name).click()])
  return readFile(await file.path())
}
async function checkSize() {
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth + 1), true)
}
try {
  const response = await page.request.get(origin + '/api/tasks')
  assert.equal(response.status(), 200)
  const task = (await response.json()).items.find(row=>row.status==='queued')
  assert.ok(task)
  await page.goto(origin + '/#/tasks/' + task.task_id)
  await page.getByRole('region',{name:'任务状态'}).waitFor()
  await button('修改任务名称').click()
  await page.getByRole('textbox',{name:'任务名称'}).fill('数据库任务改名')
  const [renamed] = await Promise.all([
    page.waitForResponse(r=>r.request().method()==='POST' && ['/api/research','/api/tasks'].includes(new URL(r.url()).pathname)),
    button('保存名称').click(),
  ])
  assert.equal(renamed.status(),200, await renamed.text())
  assert.equal((await renamed.json()).task_name,'数据库任务改名')
  await page.getByRole('region',{name:'任务状态'}).getByText('数据库任务改名',{exact:true}).waitFor()
  await page.reload()
  await page.getByRole('region',{name:'任务状态'}).getByText('数据库任务改名',{exact:true}).waitFor()
  await page.goto(origin + '/#/system/database')
  await button('删除').waitFor()
  assert.equal(await button('删除').count(),1)
  await checkSize()
  await button('待核对').click()
  await page.getByText('暂无可展示的已记录数据。',{exact:true}).waitFor()
  await button('回测结果').click()
  const raw = await download('导出原件')
  assert.equal(JSON.parse(raw).details[0].id,'AA')
  const manual = await download('导出人工记录')
  assert.equal(createHash('sha256').update(manual).digest('hex'), process.argv[3])
  await page.setViewportSize({width:375,height:812})
  await checkSize()
  await button('任务').click()
  await button('删除').focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog',{name:'确认删除数据库任务'})
  await dialog.waitFor()
  await page.waitForFunction(()=>document.activeElement.textContent.trim()==='取消')
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  await button('删除').click()
  const [deleted] = await Promise.all([
    page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/database/delete'),
    button('确认删除').click(),
  ])
  assert.equal(deleted.status(),200, await deleted.text())
  assert.equal((await deleted.json()).task_id,task.task_id)
  await page.getByText('任务已删除，专属附件已清理').waitFor()
  await button('查看批次').click()
  await button('返回全部任务').waitFor()
  await page.getByRole('region',{name:'批次',exact:true}).waitFor()
  await checkSize()
  await button('返回全部任务').click()
  await page.getByRole('link',{name:'维护人工记录'}).click()
  const fromEditor = await download('JSON 导出')
  assert.deepEqual(fromEditor, manual)
  assert.deepEqual(errors, [])
} catch(error) {
  console.error('Browser check failed', page.url(), errors, (await page.locator('body').innerText()).slice(-700))
  throw error
} finally {
  await browser.close()
}
