// Pure request builder. Python FieldPrestudyGroup owns exact pin verification,
// task identity, 1-slot admission, durable budget and simulation receipts.
const shaPattern=/^[0-9a-f]{64}$/
const validId=x=>typeof x==='string' && /^[A-Za-z0-9_-]{1,120}$/.test(x)
function positiveInt(x,name) {
  if(x===''||x===undefined||x===null||!Number.isSafeInteger(Number(x))||Number(x)<1) throw new Error(name+'必须为正整数')
  return Number(x)
}
export function prestudySelectionCount(groups) {
  return Object.values(groups||{}).reduce((total,item)=>total+Object.keys(item||{}).length,0)
}
export function makePrestudyRequest(scope,selection,budgets,total){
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
    const max_simulations=positiveInt(budgets[dataset_id],'Dataset '+dataset_id+' 预算')
    if(max_simulations>1200)throw new Error('单 Dataset 最大预算为 1200')
    return {dataset_id,field_refs,max_simulations}
  })
  const max_simulations_total=positiveInt(total,'诊断表达式总预算')
  if(max_simulations_total>1200 || groups.reduce((sum,row)=>sum+row.max_simulations,0)!==max_simulations_total)
    throw new Error('总预算须在 1–1200 且等于各 Dataset 明确分配预算之和')
  return {region:scope.region,delay:1,universe:scope.universe,
    groups,max_simulations_total,allow_brain_simulation:true}
}
