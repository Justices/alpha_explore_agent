<script setup>
import {computed} from 'vue'
import {ElButton,ElOption,ElPagination,ElSelect} from 'element-plus'
import 'element-plus/es/components/pagination/style/css'
import 'element-plus/es/components/select/style/css'

const props=defineProps({
  result:{type:Object,default:null}, pageSize:{type:Number,default:20}, busy:Boolean,
  sizes:{type:Array,default:()=>[20,50,100]}, showSize:{type:Boolean,default:true}
})
const emit=defineEmits(['page','size'])
// Field queries may use a size of 25 even when the general list default is 20.
const choices=computed(()=>[...new Set([...props.sizes,props.pageSize])].sort((a,b)=>a-b))
function changePage(value){
  if(!props.busy && value!==props.result?.page && value>=1 && value<=props.result?.total_pages)emit('page',value)
}
</script>
<template>
  <div v-if="result && result.total>0" class="pagination-controls">
    <span class="count">共 {{result.total}} 条 · 第 {{result.page}}/{{result.total_pages}} 页</span>
    <div v-if="showSize && (result.total>choices[0] || pageSize!==sizes[0])" class="size-selector">
      <span>每页</span>
      <ElSelect aria-label="每页" size="small" :model-value="pageSize" :disabled="busy" @change="emit('size',$event)">
        <ElOption v-for="size in choices" :key="size" :value="size" :label="String(size)"/>
      </ElSelect>
    </div>
    <nav v-if="result.total_pages>1" class="pager" aria-label="翻页">
      <ElButton text size="small" :disabled="busy||result.page<=1" @click="changePage(1)">首页</ElButton>
      <ElPagination size="small" background layout="prev, pager, next" prev-text="上页" next-text="下页"
        :pager-count="5" :current-page="result.page" :page-size="pageSize" :page-count="result.total_pages"
        :disabled="busy" @update:current-page="changePage"/>
      <ElButton text size="small" :disabled="busy||result.page>=result.total_pages" @click="changePage(result.total_pages)">末页</ElButton>
    </nav>
  </div>
</template>
<style scoped>
.pagination-controls,.size-selector,.pager{display:flex;align-items:center;gap:8px}
.pagination-controls{flex-wrap:wrap;padding:12px 17px;color:var(--muted);font-size:13px;container-type:inline-size}
.count{margin-right:auto}
.size-selector .el-select{width:76px}
.pager{gap:3px}
.pager :deep(.el-pager li.is-active){color:#06241f}
.pager :deep(.el-pagination button){padding-inline:7px}
@container(max-width:470px){
  .pager{flex-basis:100%;justify-content:space-between}
  .pager :deep(.el-pager){display:none}
  .pager :deep(.el-pagination button){min-height:32px;min-width:44px}
}
</style>
