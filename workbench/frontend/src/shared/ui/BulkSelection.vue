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
  <div v-if="selected.length||allResults||(pageKeys.length&&!overflow)" class="bulk-selection actions" role="group" aria-label="批量选择">
    <button v-if="!overflow" type="button" :disabled="busy||!pageKeys.length||pageSelected===pageKeys.length" @click="emit('select-page')">全选当前页</button>
    <button v-if="allResults" type="button" :disabled="busy||!pageKeys.length" @click="emit('select-all')">全选当前搜索结果</button>
    <button v-if="pageSelected" type="button" :disabled="busy" @click="emit('deselect-page')">取消当前页选择</button>
    <button v-if="selected.length" type="button" :disabled="busy" @click="emit('clear')">清空选择</button>
    <span class="muted">已选 {{selected.length}}<template v-if="Number.isFinite(limit)"> / {{limit}}</template></span>
  </div>
</template>
