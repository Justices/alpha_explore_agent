// Platform coverage is a fraction. Unknown and zero must remain distinct.
export function coverageLabel(value){
  return typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=1
    ? (value*100).toFixed(2)+'%' : '未知'
}
export function alphaCountLabel(value){
  return Number.isSafeInteger(value)&&value>=0?value.toLocaleString('en-US'):'未知'
}
export function unitsLabel(value){
  return typeof value==='string'&&value.trim()?value:'未知'
}

export function entityLabel(value){
  if(typeof value==='string'&&value.trim())return value
  return value?.name||value?.id||'未知'
}
export function themesLabel(row){
  if(Array.isArray(row.themes))return row.themes.length?row.themes.map(entityLabel).join('、'):'无'
  return row.theme===true?'是（旧标记）':row.theme===false?'无（旧标记）':'未知'
}
export function multiplierLabel(value){
  return typeof value==='number'&&Number.isFinite(value)&&value>=0?String(value)+'×':'未知'
}
export function flagLabel(value){return value===true?'是':value===false?'否':'未知'}
export const fieldAttributeColumns=[
  {key:'type',label:'类型'},
  {key:'alpha_count',label:'Alpha 数量',class:'field-numeric'},
  {key:'user_count',label:'User 数量',class:'field-numeric'},
  {key:'coverage',label:'Data Coverage',class:'field-numeric'},
  {key:'date_coverage',label:'Date Coverage',class:'field-numeric'},
  {key:'pyramid_multiplier',label:'Pyramid Multiplier',class:'field-numeric'},
  {key:'themes',label:'Themes',class:'wrap'},
  {key:'underutilized',label:'Underutilized'},
  {key:'date_created',label:'Date Created'}
]
export const fieldMetadataColumns=[
  ...fieldAttributeColumns,
  {key:'dataset',label:'Dataset',class:'wrap'},
  {key:'category',label:'Category',class:'wrap'},
  {key:'subcategory',label:'Subcategory',class:'wrap'},
  {key:'region',label:'Region'},
  {key:'delay',label:'Delay'},
  {key:'universe',label:'Universe'}
]
export const platformCatalogColumns=[
  ...fieldMetadataColumns,
  {key:'definition_sha256',label:'字段定义指纹',class:'mono'}
]
export function fieldMetadataLabel(row,key){
  if(key==='definition_sha256')return row.definition_sha256?.slice(0,12)||'未提供'
  if(key==='alpha_count'||key==='user_count')return alphaCountLabel(row[key])
  if(key==='coverage'||key==='date_coverage')return coverageLabel(row[key])
  if(key==='pyramid_multiplier')return multiplierLabel(row[key])
  if(key==='themes')return themesLabel(row)
  if(key==='underutilized')return flagLabel(row[key])
  if(['dataset','category','subcategory'].includes(key))return entityLabel(row[key])
  return row[key]??'未知'
}
