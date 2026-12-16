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
