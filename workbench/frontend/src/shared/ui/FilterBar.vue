<script setup>
defineProps({query:{type:String,default:''},direction:{type:String,default:'desc'},busy:Boolean,
  placeholder:{type:String,default:'ID / 状态'},sortLabel:{type:String,default:'排序'}})
const emit=defineEmits(['update:query','search','order','refresh'])
</script>
<template>
  <form class="actions" @submit.prevent="emit('search')">
    <slot />
    <label class="filter-search">搜索<input :value="query" type="search" maxlength="200" :placeholder="placeholder" @input="emit('update:query',$event.target.value)" /></label>
    <button type="submit" :disabled="busy">查询</button>
    <label>{{sortLabel}}<select :value="direction" :disabled="busy" @change="emit('order',$event.target.value)">
      <option value="desc">降序</option><option value="asc">升序</option>
    </select></label>
    <button type="button" :disabled="busy" @click="emit('refresh')">刷新列表</button>
  </form>
</template>
