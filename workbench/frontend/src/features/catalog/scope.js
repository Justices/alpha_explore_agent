// Pure platform-scope projection. Do not invent a default Region/Delay/Universe.
export function regions(scopes) {
  return [...new Set((scopes || []).map(x => x.region).filter(Boolean))].sort()
}
export function delays(scopes, region) {
  return [...new Set((scopes || []).filter(x => x.region === region).map(x => x.delay)
    .filter(x => x === 0 || x === 1))].sort((a,b)=>a-b)
}
export function universes(scopes, region, delay) {
  return [...new Set((scopes || []).filter(x=>x.region===region && String(x.delay)===String(delay))
    .flatMap(x=>Array.isArray(x.universes)?x.universes:[]))].sort()
}
export function exactScope(selection, scopes) {
  return !!selection.region && ['0','1'].includes(String(selection.delay)) &&
    !!selection.universe && universes(scopes,selection.region,selection.delay).includes(selection.universe)
}
export function changeScope(selection, field, value) {
  if (field==='region') return {region:value,delay:'',universe:''}
  if (field==='delay') return {region:selection.region,delay:value,universe:''}
  if (field==='universe') return {...selection,universe:value}
  throw new Error('Scope dimension is not supported')
}
