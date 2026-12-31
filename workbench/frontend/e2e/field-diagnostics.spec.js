import {choose,chooseScope,confirmModal,dropdown} from './controls.js'
import { test, expect } from '@playwright/test'
import { mockPage, mockDatasetPage } from './mock-pages.js'

const scope={region:'USA',delay:1,universe:'TOP3000'}
const query='?region=USA&delay=1&universe=TOP3000&dataset=sample'
const task='a'.repeat(32), digest='b'.repeat(64)
const probe=(parameter,long,short)=>({
  parameter,status:'PARTIAL',fresh:true,adapter:'vec_avg',counts:{long_count:long,short_count:short},
  observed_at:'2026-12-17T08:00:00+00:00',source_sha256:digest,
})
const field={
  id:'example_x',dataset_id:'sample',description:'Offline example',type:'VECTOR',
  profile_status:'STALE',profile_sha256:digest,profile_scope:{...scope,decay:0,neutralization:'NONE'},
  diagnostics:{
    nominal_coverage:{status:'CATALOG_ONLY',coverage:0.825,date_coverage:0},
    nonzero_ratio:{status:'PARTIAL',zero_fraction:0.3,observations:[probe('nonzero',1200,12)]},
    update_cadence:{status:'PARTIAL',observations:[probe(5,15,80),probe(21,25,70),probe(66,30,60)]},
    value_bounds:{status:'UNKNOWN',unmeasured_reasons:['BUDGET_SKIPPED']},
    sign_and_center:{status:'PARTIAL',observations:[probe('negative',0,124)]},
    distribution_shape:{status:'UNKNOWN',unmeasured_reasons:['UNSUPPORTED']},
  },
}
const family={family_id:'f1',label:'Sample family',member_count:10}
async function install(page){
  const reads=[],writes=[],profileReads=[]
  await page.route('**/api/**',async route=>{
    const request=route.request(),{pathname,searchParams:p}=new URL(request.url())
    if(request.method()!=='GET'){
      writes.push(pathname)
      return route.fulfill({status:403,json:{}})
    }
    reads.push(pathname)
    let body={}
    if(pathname==='/api/credentials')body={pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true}
    if(pathname==='/api/data-profiles'){
      const kind=p.get('kind')
      profileReads.push([kind,p.get('dataset_id'),p.get('page_size')])
      const rows=kind==='fields'?[field,{id:'empty',dataset_id:'sample',diagnostics:{}}]:
        kind==='datasets'?[{id:'sample'}]:[]
      body={...mockPage(rows,p),source:'LOCAL_CACHE_ONLY',kind,scope,scopes:[scope],dataset_id:'sample'}
    }
    if(pathname==='/api/catalog/settings')body={source:'BRAIN',native_field_filter:true,scopes:[{...scope,universes:['TOP3000']}]}
    if(pathname==='/api/catalog/datasets')body=mockDatasetPage({
      ...scope,datasets:[{id:'sample',name:'sample',categories:[]}],complete:true,categories:[],missing_universes:[],
    },p)
    if(pathname==='/api/catalog/fields')body={
      scope,items:[{...field,...scope,dataset:'sample',category:'Analyst',subcategory:'Estimates',
        diagnostic_progress:{total:12,measured:5,catalog:1,blocked:6,status:'INCOMPLETE',missing:[]},
        date_created:'2026-07-01',definition_sha256:digest,semantic_status:'NOT_FOUND'}],
      datasets:[{id:'sample'}],scan_mode:'sequential_dataset_partitions',complete:true,
      partition_dataset_id:'sample',partition_count:1,completed_partitions:1,next_cursor:null,
    }
    if(pathname==='/api/data-profiles/structure'){
      body=p.get('kind')==='family_members'?{
        dataset_id:'sample',family_id:'f1',taxonomy_sha256:digest,family,semantics:{status:'UNKNOWN'},
        complete:true,...mockPage([],p),diagnostics:{dimensions:{
          update_cadence:{members:10,observed:7,unmeasured:3,comparable:4,incomparable:3},
        }},
      }:{dataset:{id:'sample'},storage_type_groups:[],taxonomy_sha256:digest,
        classified_profiles:{field_families:[family]}}
    }
    if(pathname==='/api/tasks/'+task+'/detail')body={
      task_id:task,task_kind:'prestudy',workflow:'regular',status:'exited',available_actions:[],recovery_choices:[],
    }
    if(pathname==='/api/prestudy-results')body={
      task_id:task,scope:{...scope,dataset_id:'analyst39'},source:'LOCAL_PRESTUDY_EVIDENCE',...mockPage([
        {id:'saved',task_id:task,field_id:field.id,dimension:'update_cadence',status:'VERIFIED',
          batch_id:'batch01',long_count:0,short_count:7,updated_at:'2026-12-01T05:00:00Z'},
        {id:'pending',task_id:task,status:'CLAIM_PENDING',field_id:field.id,dimension:'sign_and_center'},
        {id:'error',task_id:task,status:'UNKNOWN',field_id:field.id,dimension:'value_bounds'}
      ],p),
    }
    return route.fulfill({json:body})
  })
  return {reads,writes,profileReads}
}

test('local profile presents readable measurements and evidence without additional reads or writes',async({page})=>{
  const {reads,writes,profileReads}=await install(page)
  await page.goto('/#/data/fields'+query)
  const trigger=page.getByRole('button',{name:'查看六维诊断 example_x'})
  await expect(trigger).toContainText('3 / 6 维有计数')
  await expect(page.getByText(/USA \/ D1 \/ TOP3000/)).toBeVisible()
  await expect(page.getByRole('combobox',{name:'Region'})).toHaveCount(0)
  await expect(page.getByRole('group',{name:'平台字段筛选条件'})).toHaveCount(0)
  await expect(trigger).toBeInViewport()
  await page.getByText('高级筛选').click()
  await expect(page.getByRole('group',{name:'平台字段筛选条件'})).toBeVisible()
  await page.getByText('高级筛选').click()
  const before=[...reads]
  await trigger.focus()
  await page.keyboard.press('Enter')
  const detail=page.getByRole('dialog',{name:'example_x 六维诊断'})
  await expect(detail.getByRole('heading',{level:3})).toHaveText(['名义覆盖率','非零比例','更新节奏','取值边界','符号与中心','分布形态'])
  await expect(detail.locator('pre')).toHaveCount(0)
  await expect(detail).toContainText('82.50%')
  await expect(detail).toContainText('画像已过期')
  await expect(detail.getByRole('region',{name:'名义覆盖率'})).toContainText('0.00%')
  await expect(detail.getByRole('region',{name:'非零比例'})).toContainText('30.00%')
  await expect(detail.getByRole('region',{name:'非零比例'})).toContainText('1,200')
  await expect(detail.getByRole('cell',{name:'0',exact:true})).toBeVisible()
  await expect(detail).toContainText('预算不足')
  await expect(detail).toContainText('当前记录缺少诊断条件依据，无法核验补测范围')
  await expect(detail).toContainText('不支持')
  await detail.getByText('观测依据 · 3 条').click()
  await expect(detail.getByRole('region',{name:'更新节奏'})).toContainText('vec_avg')
  await expect(detail.getByRole('region',{name:'更新节奏'})).toContainText(digest)
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await page.getByRole('button',{name:'查看六维诊断 empty'}).click()
  await expect(page.getByRole('dialog')).toContainText('当前没有可核对的探针计数')
  await expect(page.getByRole('dialog')).not.toContainText('82.50%')
  expect(reads).toEqual(before)
  await expect(page.getByRole('table',{name:'本地 Dataset'})).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.getByRole('button',{name:'返回数据集列表'}).click()
  await expect(page.getByRole('table',{name:'本地 Dataset'})).toContainText('sample')
  await page.getByRole('button',{name:'查看字段'}).click()
  await expect(trigger).toBeVisible()
  await expect(page.getByRole('button',{name:'返回数据集列表'})).toBeFocused()
  expect(profileReads).toEqual([
    ['scopes',null,'25'],['datasets','sample','1'],['fields','sample','25'],
    ['datasets',null,'20'],['fields','sample','25'],
  ])
  expect(writes).toEqual([])
})

test('prestudy on a narrow screen separates frozen scope, diagnostic settings and unverified results',async({page})=>{
  await page.setViewportSize({width:375,height:780})
  const {writes}=await install(page)
  await page.goto('/#/tasks/'+task)
  await page.getByRole('navigation',{name:'任务视图切换'}).getByRole('link',{name:'字段诊断结果'}).click()
  await expect(page.getByText('更新节奏',{exact:true})).toBeVisible()
  await expect(page.getByText('0 / 7',{exact:true})).toBeVisible()
  await expect(page.getByText(/同一条件已有任务/)).toBeVisible()
  await expect(page.getByRole('link',{name:'查看当前画像'}).first()).toHaveAttribute('href',/dataset=analyst39/)
  await expect(page.getByRole('button',{name:/查看六维诊断/})).toHaveCount(0)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true)
  expect(writes).toEqual([])
})

test('profile field rows omit repeated scope and fingerprint only in the profile view',async({page})=>{
  const {reads,writes}=await install(page)
  await page.setViewportSize({width:1710,height:980})
  const attributes=['类型','Alpha 数量','User 数量','Data Coverage','Date Coverage',
    'Pyramid Multiplier','Themes','Underutilized','Date Created']
  const table=page.getByRole('table',{name:'字段目录',exact:true})
  await page.goto('/#/data-intelligence'+query)
  await expect(page.getByRole('tab',{name:'数据集画像'})).toHaveAttribute('aria-selected','true')
  await expect(dropdown(page,'Dataset')).toContainText('sample')
  await page.getByRole('tab',{name:'字段目录',exact:true}).click()
  await page.getByLabel('字段 ID / 描述').fill(field.id)
  await page.getByRole('button',{name:'查询',exact:true}).click()
  await expect(table.getByRole('columnheader')).toHaveText([
    'Field ID / 描述','六维诊断',...attributes,'语义状态（非平台事实）'
  ])
  await expect(table.getByRole('cell')).toHaveCount(12)
  await expect(table.getByRole('cell').last()).toHaveText('暂无画像')
  await expect(table).not.toContainText(digest.slice(0,12))
  expect(await table.evaluate(el=>el.offsetWidth<=el.parentElement.clientWidth)).toBe(true)
  await expect(table.getByRole('button',{name:'查看六维诊断 example_x'})).toBeVisible()

  const beforeSwitch=reads.slice()
  await page.getByRole('tab',{name:'数据集画像'}).click()
  await expect(table).not.toBeVisible()
  await expect(page.getByRole('heading',{name:'字段族与代表证据'})).toBeVisible()
  await page.getByRole('tab',{name:'字段目录'}).click()
  await expect(page.getByLabel('字段 ID / 描述')).toHaveValue(field.id)
  await expect(table).toBeVisible()
  expect(reads).toEqual(beforeSwitch)

  await page.goto('/#/catalog')
  await expect(page.getByRole('heading',{name:'选择研究范围'})).toBeVisible()
  await expect(page.getByRole('tablist')).toHaveCount(0)
  await chooseScope(page,'USA','D1','TOP3000')
  await choose(page,'Dataset','sample')
  await page.locator('.form-row').getByRole('button',{name:'查询',exact:true}).click()
  await expect(table.getByRole('columnheader')).toHaveText([
    'Field ID / 描述',...attributes,'Dataset','Category','Subcategory','Region','Delay','Universe','字段定义指纹'
  ])
  await expect(table.getByRole('cell').last()).toHaveText(digest.slice(0,12))
  expect(writes).toEqual([])
})

test('family comparison preserves the full member denominator and catalog uses the same detail view',async({page})=>{
  const {writes}=await install(page)
  await page.goto('/#/data-intelligence'+query)
  await choose(page,'字段族','Sample family · 10')
  await page.getByRole('button',{name:'读取字段族'}).click()
  await page.getByText('六维观测可比性（全族）').click()
  const panel=page.getByRole('table',{name:'全族六维观测可比性'})
  await expect(panel.getByRole('row',{name:/更新节奏/}).getByRole('cell')).toHaveText(['7 / 10','3','4','3'])
  await expect(panel.getByRole('row',{name:/分布形态/})).toContainText('未知')
  await page.getByRole('tab',{name:'字段目录',exact:true}).click()
  await page.getByRole('button',{name:'查询',exact:true}).click()
  await page.getByRole('button',{name:'查看六维诊断 example_x'}).click()
  await expect(page.getByRole('dialog')).toContainText('距上次变化 < 21 日')
  expect(writes).toEqual([])
})

test('profile tabs share scope, isolate graph navigation and keep the original category query',async({page})=>{
  const {reads,writes}=await install(page)
  const categories=[{id:'analyst',name:'Analyst'}]
  const graphs=[],fields=[]
  await page.route('**/api/catalog/datasets?**',route=>route.fulfill({json:mockDatasetPage({
    ...scope,datasets:[{id:'sample',name:'Sample',categories:['analyst']}],complete:true,categories,missing_universes:[],
  },new URL(route.request().url()).searchParams)}))
  await page.route('**/api/data-profiles/structure?**',route=>{
    const params=new URL(route.request().url()).searchParams
    if(params.get('kind')!=='categories')return route.fallback()
    return route.fulfill({json:{view:'categories',scope,complete:true,category_count:1,
      unique_dataset_count:1,uncategorized_count:0,...mockPage(categories,params)}})
  })
  await page.route('**/api/data-profiles/graph?**',route=>{
    const p=new URL(route.request().url()).searchParams
    graphs.push(Object.fromEntries(p))
    const id=p.get('category_id')||p.get('dataset_id'),member=id==='analyst'?'sample':field.id
    return route.fulfill({json:{root:digest,version:digest,member_count:1,offset:0,next_offset:null,
      complete:true,omitted_classification_edges:0,nodes:[{id:'from',label:id},{id:'to',label:member}],
      edges:[{source:'from',target:'to',type:'PLATFORM_CONTAINS'}]}})
  })
  await page.route('**/api/catalog/fields?**',route=>{
    fields.push(Object.fromEntries(new URL(route.request().url()).searchParams))
    return route.fallback()
  })
  await page.setViewportSize({width:375,height:850})
  await page.goto('/#/data-intelligence')
  const tab=name=>page.getByRole('tab',{name,exact:true})
  const visible=page.getByRole('tabpanel')
  await expect(page.getByRole('tab')).toHaveText(['分类概览','数据集画像','字段目录','关系图谱'])
  await expect(tab('分类概览')).toHaveAttribute('aria-selected','true')
  await expect(page.getByText('请先在上方选择地区、延迟和股票池。')).toBeVisible()
  await tab('分类概览').press('ArrowRight')
  await expect(tab('数据集画像')).toBeFocused()
  await tab('数据集画像').press('Enter')
  await expect(tab('数据集画像')).toHaveAttribute('aria-selected','true')
  await chooseScope(page,'USA','D1','TOP3000')
  await expect(page.getByRole('button',{name:'查询',exact:true})).toBeDisabled()
  await tab('分类概览').click()
  const search=page.getByLabel('Category / Dataset 搜索')
  await search.fill('analyst')
  await search.press('Enter')
  await visible.getByRole('button',{name:'分类关系图'}).click()
  await expect(tab('关系图谱')).toHaveAttribute('aria-selected','true')
  await expect(dropdown(page,'图谱对象')).toContainText('Analyst')
  await visible.getByRole('button',{name:'下钻 Dataset'}).click()
  await expect(tab('数据集画像')).toHaveAttribute('aria-selected','true')
  await expect(dropdown(page,'Dataset')).toContainText('sample')
  await tab('字段目录').click()
  await page.getByText('高级筛选',{exact:true}).click()
  await choose(page,'Type','GROUP')
  await page.getByRole('checkbox',{name:/使用平台原生筛选/}).press('Space')
  await page.locator('summary').filter({hasText:'高级筛选'}).click()
  await expect(page.locator('summary').filter({hasText:'高级筛选'})).toContainText('已设置 1 项） · 平台原生筛选（联网）')
  await tab('数据集画像').click()
  await visible.getByRole('button',{name:'分类关系图'}).click()
  await expect(dropdown(page,'图谱对象')).toContainText('Dataset · sample')
  await visible.getByRole('button',{name:'查看字段'}).click()
  await expect(tab('字段目录')).toHaveAttribute('aria-selected','true')
  await expect(page.getByLabel('字段 ID / 描述')).toHaveValue(field.id)
  await expect(visible.getByRole('table',{name:'字段目录'})).toContainText(field.id)
  expect(fields).toHaveLength(1)
  expect(fields[0]).toMatchObject({dataset_id:'sample',q:field.id})
  expect(fields[0]).not.toHaveProperty('filter_source')
  expect(fields[0]).not.toHaveProperty('field_type')
  await tab('分类概览').click()
  await expect(search).toHaveValue('analyst')
  await expect(visible.getByRole('heading',{name:'Analyst'})).toBeVisible()
  await page.setViewportSize({width:375,height:450})
  await page.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight))
  await tab('关系图谱').click()
  await expect(dropdown(page,'图谱对象')).toBeInViewport()
  await expect(visible.getByRole('table',{name:'分类关系图谱'})).toContainText(field.id)
  expect(graphs.map(p=>p.category_id||p.dataset_id)).toEqual(['analyst','sample'])
  await choose(page,'图谱对象','Category · Analyst')
  await expect(visible.getByRole('table')).toHaveCount(0)
  await visible.getByRole('button',{name:'查询图谱'}).click()
  await expect(visible.getByRole('button',{name:'下钻 Dataset'})).toBeVisible()
  expect(graphs[2].category_id).toBe('analyst')
  await choose(page,'Category（可选）','Analyst')
  await expect(visible.getByRole('button',{name:'查询图谱'})).toBeDisabled()
  await tab('字段目录').click()
  await expect(page.getByLabel('字段 ID / 描述')).toHaveValue('')
  await expect(visible.getByRole('table')).toHaveCount(0)
  await expect(visible).toHaveCount(1)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  expect(reads.filter(path=>path==='/api/data-profiles/structure')).toHaveLength(1)
  expect(writes).toEqual([])
})

test('profile errors stay in their pane and late data cannot cross a scope change',async({page})=>{
  const {writes}=await install(page)
  await page.route('**/api/catalog/settings',route=>route.fulfill({json:{
    source:'BRAIN',scopes:[{...scope,universes:['TOP3000','TOP1000']}]
  }}))
  await page.route('**/api/catalog/datasets?**',route=>{
    const p=new URL(route.request().url()).searchParams
    if(p.get('universe')!=='TOP1000')return route.fallback()
    return route.fulfill({json:mockDatasetPage({...scope,universe:'TOP1000',
      complete:false,missing_universes:['TOP1000'],categories:[],datasets:[]},p)})
  })
  let release
  const gate=new Promise(resolve=>{release=resolve})
  await page.route('**/api/catalog/fields?**',async route=>{
    await gate
    return route.fallback()
  })
  await page.route('**/api/data-profiles/graph?**',route=>route.fulfill({status:409,json:{error:'图谱版本已过期'}}))
  await page.goto('/#/data-intelligence'+query)
  await page.getByRole('button',{name:'分类关系图'}).click()
  await expect(page.getByRole('alert')).toContainText('图谱版本已过期')
  await page.getByRole('tab',{name:'字段目录'}).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  const request=page.waitForRequest('**/api/catalog/fields?**')
  await page.getByRole('button',{name:'查询',exact:true}).click()
  await request
  await page.getByRole('tab',{name:'关系图谱'}).click()
  await expect(page.getByRole('alert')).toContainText('图谱版本已过期')
  await choose(page,'Universe','TOP1000')
  await expect(page.getByText(/目录尚未完整读取/)).toBeVisible()
  release()
  await page.getByRole('tab',{name:'字段目录'}).click()
  await expect(page.getByRole('button',{name:'查询',exact:true})).toHaveCount(0)
  await choose(page,'Universe','TOP3000')
  await expect(page.getByRole('button',{name:'查询',exact:true})).toBeEnabled()
  await expect(page.getByRole('table',{name:'字段目录'})).toHaveCount(0)
  await page.getByRole('tab',{name:'关系图谱'}).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByRole('button',{name:'查询图谱'})).toBeDisabled()
  expect(writes).toEqual([])
})

test('diagnostic fill submits only after confirmation and keeps the source result unchanged',async({page})=>{
  const {writes}=await install(page)
  const missing=[['update_cadence',21],['update_cadence',66],['value_bounds',1],['value_bounds',10],
    ['value_bounds',100],['sign_and_center','positive'],['sign_and_center','negative'],
    ['sign_and_center','mean66_positive'],['distribution_shape','zscore_tail3']]
    .map(([dimension,parameter],index)=>({dimension,parameter,key:String(index+1).repeat(64)}))
  const progress={total:12,measured:2,catalog:1,blocked:0,status:'INCOMPLETE',missing,target_sha256:digest}
  const sample={...field,profile_status:'CACHED',diagnostic_progress:progress,diagnostics:{
    ...field.diagnostics,update_cadence:{status:'PARTIAL',observations:[probe(5,440,472)]},
  }}
  const receiptId='d'.repeat(32),posts=[]
  let previews=0,conflict=false
  await page.route('**/api/data-profiles?**',route=>{
    const params=new URL(route.request().url()).searchParams
    if(params.get('kind')==='diagnostic_gaps'){
      previews++
      expect(params.get('requested')).toBe(missing.map(item=>item.key).join(','))
      if(conflict)return route.fulfill({status:409,json:{error:'已有在途提交，请核对原任务'}})
      return route.fulfill({json:{missing,target_sha256:digest,gap_sha256:'d'.repeat(64)}})
    }
    if(params.get('kind')!=='fields')return route.fallback()
    return route.fulfill({json:{...mockPage([sample],params),source:'LOCAL_CACHE_ONLY',
      kind:'fields',scope,scopes:[scope],dataset_id:'sample'}})
  })
  await page.route('**/api/field-prestudy',route=>{
    posts.push(route.request().postDataJSON())
    return route.fulfill({status:202,json:{task_id:receiptId,operation_id:posts.at(-1).operation_id,
      accepted:true,gap_sha256:posts.at(-1).gap_sha256,status:'queued',max_simulations:9}})
  })
  await page.goto('/#/data/fields'+query)
  const trigger=page.getByRole('button',{name:'查看六维诊断 example_x'})
  await expect(trigger).toBeVisible()
  expect(previews).toBe(0)
  await trigger.click()
  const modal=page.getByRole('dialog')
  const action=modal.getByRole('button',{name:/一键补测缺失维度（9 条）/})
  await expect(modal).toContainText('六维诊断未完成')
  await expect(modal).toContainText('已覆盖 3 / 12 个条件')
  await modal.getByText(/待补测 9 条/).click()
  await expect(modal.locator('.fd-missing')).toContainText('距上次变化 < 21 日')
  await expect(modal.locator('.fd-missing')).not.toContainText('距上次变化 < 5 日')
  await action.click()
  await confirmModal(page,{accept:false})
  expect(posts).toHaveLength(0)
  await action.click()
  await confirmModal(page,{assert:async dialog=>{
    await expect(dialog).toContainText('真实诊断回测')
  }})
  await expect(modal.getByRole('link',{name:'查看补测任务'})).toHaveAttribute('href',new RegExp('/tasks/'+receiptId+'$'))
  await expect(action).toHaveCount(0)
  await expect(modal).toContainText('六维诊断未完成')
  expect(posts).toEqual([{...scope,dataset_id:'sample',field_id:field.id,mode:'fill_missing',
    target_sha256:digest,requested:missing.map(item=>item.key).join(','),allow_brain_simulation:true,
    gap_sha256:'d'.repeat(64),operation_id:expect.stringMatching(/^[a-f0-9]{32}$/)}])
  await page.keyboard.press('Escape')
  conflict=true
  await trigger.click()
  await expect(modal.getByRole('alert')).toContainText('已有在途提交')
  await expect(action).toHaveCount(0)
  expect(posts).toHaveLength(1)
  expect(writes).toEqual([])
})

test('a task links to the current profile for complete and incomplete field diagnostics on mobile',async({page})=>{
  const {writes}=await install(page)
  const row={...field,profile_status:'CACHED',
    diagnostic_progress:{total:12,measured:11,catalog:1,blocked:0,status:'COMPLETE',missing:[]}}
  const other={...row,id:'other',diagnostic_progress:{
    total:12,measured:2,catalog:1,blocked:9,status:'INCOMPLETE',missing:[]}}
  await page.route('**/api/data-profiles?**',route=>{
    const params=new URL(route.request().url()).searchParams
    if(params.get('kind')!=='fields')return route.fallback()
    const rows=[row,other].filter(item=>item.id.includes(params.get('q')||''))
    return route.fulfill({json:{...mockPage(rows,params),source:'LOCAL_CACHE_ONLY',
      kind:'fields',scope,scopes:[scope],dataset_id:'sample'}})
  })
  await page.route('**/api/prestudy-results?**',route=>route.fulfill({json:{
    task_id:task,scope:{...scope,dataset_id:'sample'},source:'LOCAL_PRESTUDY_EVIDENCE',
    ...mockPage([row,other].map(item=>({id:item.id,task_id:task,field_id:item.id,
      status:'VERIFIED',dimension:'nonzero_ratio'})),new URL(route.request().url()).searchParams)
  }}))
  await page.setViewportSize({width:375,height:780})
  await page.goto('/#/tasks/'+task)
  await page.getByRole('navigation',{name:'任务视图切换'}).getByRole('link',{name:'字段诊断结果'}).click()
  const links=page.getByRole('link',{name:'查看当前画像'})
  await expect(links).toHaveCount(2)
  await links.first().click()
  await page.getByRole('button',{name:'查看六维诊断 example_x'}).click()
  const modal=page.getByRole('dialog')
  await expect(modal).toContainText('六维诊断条件已齐全')
  await expect(modal.getByRole('button',{name:/一键补测/})).toHaveCount(0)
  expect(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true)
  await page.keyboard.press('Escape')
  await page.goBack()
  await links.last().click()
  await page.getByRole('button',{name:'查看六维诊断 other'}).click()
  await expect(modal).toContainText('六维诊断未完成')
  await expect(modal).toContainText('已覆盖 3 / 12 个条件')
  expect(writes).toEqual([])
})
