import {agentAlphaRows,manualAlphaRows} from './compare.js'

// Apply the existing evidence-detail renderer to each exact result envelope.
// No per-page uniqueness test can promote evidence rejected by the server.
export function resultRows(source,items){
  return items.flatMap(item=>{
    if(source==='simulation'){
      if(item.evidence_status!=='VERIFIED_LOCAL_READBACK'||!item.alpha_id)return []
      return [{id:item.id,key:'simulation:'+item.id,name:item.alpha_id+' · '+item.batch_id,source:'本地回执',alphaId:item.alpha_id,workflow:item.workflow,region:item.region,status:item.status,metrics:item.metrics,settings:{region:item.region,delay:item.delay,universe:item.universe},readbackAvailable:true,evidenceAvailable:false}]
    }
    if(source==='agent'){
      if(item.entry?.alpha_id!==item.id)throw new Error('Alpha 成果标识不一致')
      return agentAlphaRows({global_alpha_pool:{status:'available',entries:[item.entry]},
        current_candidate_evaluations:item.candidate_evidence?[item.candidate_evidence]:[],
        preferred_evaluations:item.preferred_evidence?[item.preferred_evidence]:[]})
        .map(row=>({...row,key:'agent:'+row.id}))
    }
    if(item.alpha?.id!==item.id||item.alpha?.caseId!==item.case?.id)throw new Error('手工记录关联标识不一致')
    return manualAlphaRows({cases:[item.case],alphas:[item.alpha]}).map(row=>({...row,key:'manual:'+row.id}))
  })
}
