export function validatePage(body,pageSize){
  if(!Array.isArray(body?.items)||!Number.isInteger(body.total)||body.total<0||
     !Number.isInteger(body.page)||body.page<1||body.page_size!==pageSize||
     !Number.isInteger(body.total_pages)||body.total_pages!==Math.max(1,Math.ceil(body.total/pageSize))||
     body.page>body.total_pages||body.items.length!==Math.min(pageSize,Math.max(0,body.total-(body.page-1)*pageSize)))
    throw new Error('服务端分页契约不匹配')
  return body
}
