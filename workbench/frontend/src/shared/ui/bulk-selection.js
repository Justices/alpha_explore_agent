// Atomic union: never silently truncate a bulk action at a domain limit.
export function uniqueKeys(keys){return [...new Set(keys)]}
export function mergeSelection(selected,keys,limit=Infinity){
  const merged=uniqueKeys([...selected,...keys])
  return merged.length<=limit?merged:null
}
export function removeSelectionKeys(selected,keys){
  const removed=new Set(keys)
  return selected.filter(key=>!removed.has(key))
}
