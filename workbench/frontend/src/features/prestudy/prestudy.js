// Pure request builder. Python FieldPrestudyGroup owns exact pin verification,
// task identity, shared slot admission, durable budget and simulation receipts.
const shaPattern=/^[0-9a-f]{64}$/
const validId=x=>typeof x==='string' && /^[A-Za-z0-9_-]{1,120}$/.test(x)
export function prestudySelectionCount(groups) {
  return Object.values(groups||{}).reduce((total,item)=>total+Object.keys(item||{}).length,0)
}
// Display-only mirror of the server's sorted Dataset allocation. The server
// independently derives and seals the actual budgets; no client limits trusted.
export function previewProbeBudget(groups,cap){
  const capacities=Object.fromEntries(groups.map(row=>[row.dataset_id,row.field_refs.length*12]))
  const names=Object.keys(capacities).sort()
  const total=Object.values(capacities).reduce((a,b)=>a+b,0)
  const limit=cap===null||cap===undefined||cap===''?total:Number(cap)
  if(!names.length||!Number.isSafeInteger(limit)||limit<names.length||limit>total)
    throw new Error('总预算必须至少覆盖每个 Dataset 一条且不超过完整模板上限')
  const limits=Object.fromEntries(names.map(name=>[name,0]))
  let remaining=limit
  while(remaining){
    for(const name of names)if(remaining&&limits[name]<capacities[name]){limits[name]++;remaining--}
  }
  return {total:limit,limits}
}
export function makePrestudyRequest(scope,selection,cap=null,slots=1){
  if(!Number.isInteger(slots)||slots<1||slots>8)throw new Error('每个 Dataset 的回测槽位必须是 1–8 的整数')
  if(!validId(scope?.region)||String(scope.delay)!=='1'||!validId(scope.universe)) {
    throw new Error('字段实测仅支持合法 Region / Delay 1 / Universe')
  }
  const datasets=Object.entries(selection||{}).filter(([,fields])=>fields && Object.keys(fields).length).sort(([a],[b])=>a.localeCompare(b))
  if(!datasets.length || datasets.length>16)throw new Error('请选择 1–16 个 Dataset')
  const count=prestudySelectionCount(selection)
  if(count>100)throw new Error('最多选择 100 个明确 Field ID')
  const groups=datasets.map(([dataset_id,fields])=>{
    if(!validId(dataset_id))throw new Error('Dataset ID 无效')
    const field_refs=Object.entries(fields).sort(([a],[b])=>a.localeCompare(b))
    if(field_refs.some(([id,digest])=>!validId(id)||!shaPattern.test(digest)))throw new Error('Field ID 或定义指纹无效')
    return {dataset_id,field_refs}
  })
  const budget=previewProbeBudget(groups,cap)
  return {region:scope.region,delay:1,universe:scope.universe,
    groups,simulation_slots:slots,allow_brain_simulation:true,
    ...(cap!==null&&cap!==undefined&&cap!==''?{simulation_budget_cap:budget.total}:{})}
}
