import { getJson } from './http.js'
export const sortOptions={
  candidate:{updated_at:'更新时间',alpha_id:'Alpha ID',workflow:'工作流',status:'审核状态',ra_fail_count:'RA fail count',sharpe:'Sharpe',fitness:'Fitness',turnover:'Turnover',drawdown:'Drawdown',prod:'PC',self:'SC',pairwise:'组内相关性'},
  preferred:{updated_at:'更新时间',alpha_id:'Alpha ID',workflow:'工作流',status:'复核状态',sharpe:'Sharpe',fitness:'Fitness',turnover:'Turnover',weight:'最大权重'}
}
export async function readEvaluations({kind,page=1,pageSize=20,sort='updated_at',direction='desc',pageVersion,signal}){
  if (!sortOptions[kind] || !Object.hasOwn(sortOptions[kind],sort) || ![10,20,50,100].includes(pageSize)
      || !Number.isInteger(page) || page<1 || !['asc','desc'].includes(direction)) throw new Error('审核查询参数无效')
  const query=new URLSearchParams({kind,page:String(page),page_size:String(pageSize),sort,direction})
  if(pageVersion)query.set('page_version',pageVersion)
  const {body}=await getJson('/api/evaluations?'+query,{signal})
  if (body?.kind!==kind || !Array.isArray(body.rows) || !Number.isInteger(body.total) ||
      body.total<0 || !Number.isInteger(body.total_pages) || body.total_pages<1 ||
      !Number.isInteger(body.page) || body.page<1 || body.page>body.total_pages ||
      body.page_size!==pageSize || body.sort!==sort || body.direction!==direction) {
    throw new Error('审核历史响应格式不一致，不能当作成功结果')
  }
  return body
}
export function evidenceOrigin(row) {
  return row?.evidence_origin==='OFFLINE_DOMAIN_MOCK' ? '离线模拟（非平台证据）' :
    row?.evidence_origin || '来源未核实'
}
