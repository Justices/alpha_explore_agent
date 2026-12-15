import {getJson} from './http.js'
export async function readPage(path,{page=1,pageSize=20,q='',direction='desc',signal}={}){
  const {body}=await getJson(path+'?'+new URLSearchParams({page:String(page),page_size:String(pageSize),q,direction}),{signal})
  return validatePage(body,pageSize)
}
export function validatePage(body,pageSize){
  if(!Array.isArray(body?.items)||!Number.isInteger(body.total)||body.total<0||
     !Number.isInteger(body.page)||body.page<1||body.page_size!==pageSize||
     !Number.isInteger(body.total_pages)||body.total_pages!==Math.max(1,Math.ceil(body.total/pageSize))||
     body.page>body.total_pages||body.items.length!==Math.min(pageSize,Math.max(0,body.total-(body.page-1)*pageSize)))
    throw new Error('服务端分页契约不匹配')
  return body
}
