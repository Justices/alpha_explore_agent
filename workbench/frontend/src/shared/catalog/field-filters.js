export const fieldFilterKeys=['field_type','coverage_min','coverage_max','date_coverage_min','date_coverage_max','alpha_count_min','alpha_count_max','date_created_from','date_created_to','theme','underutilized']
export function appendFieldFilters(params,filters={}){
  for(const key of fieldFilterKeys){
    const value=filters[key]
    if(value===undefined||value===null||value===''||value===false)continue
    params.set(key,value===true?'1':String(value))
  }
  return params
}
export function validateFieldFilters(filters={}){
  for(const [low,high,max,integer] of [['coverage_min','coverage_max',100,false],['date_coverage_min','date_coverage_max',100,false],['alpha_count_min','alpha_count_max',Number.MAX_SAFE_INTEGER,true]]){
    const values=[filters[low],filters[high]].map(value=>value===undefined||value===null||value===''?null:Number(value))
    if(values.some(v=>v!==null&&(!Number.isFinite(v)||v<0||v>max||(integer&&!Number.isSafeInteger(v)))))return '请输入有效筛选范围：Coverage 0–100，Alpha 数量为非负整数。'
    if(values[0]!==null&&values[1]!==null&&values[0]>values[1])return '筛选下限不能大于上限。'
  }
  if(filters.date_created_from&&filters.date_created_to&&filters.date_created_from>filters.date_created_to)return 'Date Created 起始日期不能晚于结束日期。'
  return ''
}
