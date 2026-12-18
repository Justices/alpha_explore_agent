<script setup>
import {ElButton,ElInput,ElOption,ElSelect} from 'element-plus'
import {Refresh,Search} from '@element-plus/icons-vue'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/select/style/css'

defineProps({query:{type:String,default:''},direction:{type:String,default:'desc'},busy:Boolean,
  placeholder:{type:String,default:'ID / 状态'},sortLabel:{type:String,default:'排序'}})
const emit=defineEmits(['update:query','search','order','refresh'])
</script>
<template>
  <form class="actions filter-bar" @submit.prevent="!busy && emit('search')">
    <slot />
    <div class="filter-field filter-search">
      <span>搜索</span>
      <ElInput type="search" aria-label="搜索" :model-value="query" maxlength="200" :placeholder="placeholder"
        clearable :prefix-icon="Search" @update:model-value="emit('update:query',$event)"/>
    </div>
    <ElButton native-type="submit" type="primary" :disabled="busy">查询</ElButton>
    <div class="filter-field">
      <span>{{sortLabel}}</span>
      <ElSelect :aria-label="sortLabel" :model-value="direction" :disabled="busy" @change="emit('order',$event)">
        <ElOption label="降序" value="desc"/>
        <ElOption label="升序" value="asc"/>
      </ElSelect>
    </div>
    <ElButton :disabled="busy" :icon="Refresh" @click="emit('refresh')">刷新列表</ElButton>
  </form>
</template>
<style scoped>
.filter-bar{align-items:flex-end;gap:12px}
.filter-field,.filter-bar :deep(.filter-kind){display:grid;gap:5px;color:#becddf;font-size:13px;width:106px;min-width:0}
.filter-bar :deep(.filter-kind){width:144px}
.filter-bar .filter-search{width:min(300px,100%)}
@media(max-width:600px){
  .filter-bar{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px}
  .filter-bar :deep(.filter-kind){grid-column:1/-1;width:100%}
  .filter-field,.filter-bar .filter-search{width:100%}
}
</style>
