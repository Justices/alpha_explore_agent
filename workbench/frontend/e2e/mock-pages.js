// Browser fixtures only: the real server owns validation, ordering and evidence.
export function mockPage(rows,params){
  const size=Number(params.get('page_size')||20),total=rows.length,total_pages=Math.max(1,Math.ceil(total/size))
  const page=Math.max(1,Math.min(Number(params.get('page')||1),total_pages))
  return {items:rows.slice((page-1)*size,page*size),total,page,page_size:size,total_pages}
}
export function mockDatasetPage(body,params){
  if(!params.has('page'))return body
  const needle=(params.get('q')||'').toLowerCase()
  const rows=body.datasets.filter(row=>[row.id,row.name,...(row.categories||[])].some(v=>String(v||'').toLowerCase().includes(needle)))
  rows.sort((a,b)=>a.id.localeCompare(b.id)*(params.get('direction')==='desc'?-1:1))
  const page=mockPage(rows,params)
  return {region:params.get('region'),delay:Number(params.get('delay')),universe:params.get('universe'),
    catalog_version:'c'.repeat(64),catalog_count:body.datasets.length,
    ...(params.get('include_ids')==='1'?{dataset_ids:body.datasets.map(row=>row.id)}:{}),
    ...body,...page,datasets:page.items,count_is_partial:!body.complete}
}
