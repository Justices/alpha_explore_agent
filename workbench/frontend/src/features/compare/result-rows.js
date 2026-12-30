import {agentAlphaRow,manualAlphaRows,scopeText} from './compare.js'

export function resultRows(source,items){
  if(source==='agent')return items.map(agentAlphaRow)
  if(source==='simulation'){
    return items.filter(item=>item.evidence_status==='VERIFIED_LOCAL_READBACK'&&item.alpha_id).map(item=>({
      id:item.id,key:'simulation:'+item.id,name:[item.alpha_id,item.batch_id].filter(Boolean).join(' · '),
      source:'本地回执',alphaId:item.alpha_id,workflow:item.workflow,region:item.region,scope:scopeText(item),
      simulationStatus:item.status,metrics:item.metrics,receipt:item.evidence_id,taskId:item.task_id,
      readbackAvailable:true,evidenceAvailable:false
    }))
  }
  return manualAlphaRows({cases:items.map(item=>item.case),alphas:items.map(item=>item.alpha)})
    .map(row=>({...row,key:'manual:'+row.id}))
}
