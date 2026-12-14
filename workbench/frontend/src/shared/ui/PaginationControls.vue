<script setup>
defineProps({result:{type:Object,default:null},pageSize:{type:Number,default:20},busy:Boolean,
  sizes:{type:Array,default:()=>[20,50,100]},showSize:{type:Boolean,default:true}})
const emit=defineEmits(['page','size'])
</script>
<template>
  <div class="pagination-controls">
    <span v-if="result">共 {{ result.total }} 条 · 第 {{ result.page }}/{{ result.total_pages }} 页</span>
    <span v-else class="muted">分页状态待读取</span>
    <label v-if="showSize">每页
      <select :value="pageSize" :disabled="busy" @change="emit('size',Number($event.target.value))">
        <option v-for="size in sizes" :key="size" :value="size">{{ size }}</option>
      </select>
    </label>
    <button type="button" :disabled="busy||!result||result.page<=1" @click="emit('page',1)">首页</button>
    <button type="button" :disabled="busy||!result||result.page<=1" @click="emit('page',result.page-1)">上页</button>
    <button type="button" :disabled="busy||!result||result.page>=result.total_pages" @click="emit('page',result.page+1)">下页</button>
    <button type="button" :disabled="busy||!result||result.page>=result.total_pages" @click="emit('page',result.total_pages)">末页</button>
  </div>
</template>
