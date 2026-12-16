<script setup>
import {computed} from 'vue'
import {mergeSelection,uniqueKeys} from './bulk-selection.js'
const props=defineProps({
  keys:{type:Array,default:()=>[]},selected:{type:Array,default:()=>[]},
  busy:Boolean,allResults:Boolean,limit:{type:Number,default:Infinity}
})
const emit=defineEmits(['select-page','deselect-page','select-all','clear'])
const pageKeys=computed(()=>uniqueKeys(props.keys))
const pageSelected=computed(()=>pageKeys.value.filter(key=>props.selected.includes(key)).length)
const overflow=computed(()=>mergeSelection(props.selected,pageKeys.value,props.limit)===null)
</script>
<template>
  <div class="bulk-selection actions" role="group" aria-label="批量选择">
    <button type="button" :disabled="busy||!pageKeys.length||pageSelected===pageKeys.length||overflow" @click="emit('select-page')">全选当前页</button>
    <button v-if="allResults" type="button" :disabled="busy||!pageKeys.length" @click="emit('select-all')">全选当前搜索结果</button>
    <button type="button" :disabled="busy||!pageSelected" @click="emit('deselect-page')">取消当前页选择</button>
    <button type="button" :disabled="busy||!selected.length" @click="emit('clear')">清空选择</button>
    <span class="muted">已选 {{selected.length}}<template v-if="Number.isFinite(limit)"> / {{limit}}</template></span>
    <span v-if="overflow" class="warn-text">当前页全选将超过 {{limit}} 条上限，请缩小搜索范围或减少已选项。</span>
  </div>
</template>
