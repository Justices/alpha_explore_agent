<script setup>
defineProps({result:{type:Object,default:null},pageSize:{type:Number,default:20},busy:Boolean,
  sizes:{type:Array,default:()=>[20,50,100]},showSize:{type:Boolean,default:true}})
const emit=defineEmits(['page','size'])
</script>
<template>
  <div v-if="result && result.total>0" class="pagination-controls">
    <span>共 {{ result.total }} 条 · 第 {{ result.page }}/{{ result.total_pages }} 页</span>
    <label v-if="showSize && (result.total>Math.min(...sizes) || pageSize!==sizes[0])">每页
      <select :value="pageSize" :disabled="busy" @change="emit('size',Number($event.target.value))">
        <option v-for="size in sizes" :key="size" :value="size">{{ size }}</option>
      </select>
    </label>
    <template v-if="result.total_pages>1">
      <button type="button" :disabled="busy||result.page<=1" @click="emit('page',1)">首页</button>
      <button type="button" :disabled="busy||result.page<=1" @click="emit('page',result.page-1)">上页</button>
      <button type="button" :disabled="busy||result.page>=result.total_pages" @click="emit('page',result.page+1)">下页</button>
      <button type="button" :disabled="busy||result.page>=result.total_pages" @click="emit('page',result.total_pages)">末页</button>
    </template>
  </div>
</template>
