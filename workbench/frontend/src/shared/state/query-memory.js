// In-memory navigation preferences only. Never retain server evidence or credentials.
const values=new Map()
export function recallQuery(key,fallback){
  return key&&values.has(key)?JSON.parse(JSON.stringify(values.get(key))):fallback
}
export function rememberQuery(key,value){
  if(key)values.set(key,JSON.parse(JSON.stringify(value)))
}
