// Look up pending confirmations by operation, even if the gap is no longer displayed.
export function diagnosticPending(store){
  const slot=store.pendingSlot('diagnostic.operations.v2')
  function list(){
    const raw=slot.get()
    if(!raw)return []
    const saved=JSON.parse(raw)
    if(!Array.isArray(saved)||saved.some(item=>!item?.target||!/^[a-f0-9]{32}$/.test(item.operation_id)))
      throw new Error('补测待办格式异常，请核对已保存的操作号。')
    return saved
  }
  function find(target){
    return list().find(item=>['region','delay','universe','dataset_id','field_id']
      .every(key=>item.target[key]===target[key]))
  }
  function begin(target,plan){
    if(find(target))throw new Error('原补测操作仍待核对。')
    const operation_id=crypto.randomUUID().replaceAll('-','')
    const request={operation_id,target,mode:'fill_missing',gap_sha256:plan.gap_sha256,allow_brain_simulation:true}
    slot.save(JSON.stringify([...list(),request]))
    return operation_id
  }
  function resolve(operationId){
    const remaining=list().filter(item=>item.operation_id!==operationId)
    if(remaining.length)slot.save(JSON.stringify(remaining))
    else slot.clear()
  }
  return {list,find,begin,resolve}
}

export function confirmedDiagnostic(saved,receipt){
  const canonical=value=>typeof value==='string'?value.split(',').sort().join(','):null
  if(!saved || receipt?.operation_id!==saved.operation_id || receipt.gap_sha256!==saved.gap_sha256 ||
      !Object.keys(saved.target).every(key=>key==='requested'?
        canonical(saved.target[key])===canonical(receipt.gap_target?.[key]):saved.target[key]===receipt.gap_target?.[key]) ||
      receipt.tasks?.length!==1 || receipt.tasks[0].dataset_id!==saved.target.dataset_id)
    throw new Error('回执与原补测目标或缺口摘要不匹配，请保留原操作号。')
  return receipt.tasks[0]
}
