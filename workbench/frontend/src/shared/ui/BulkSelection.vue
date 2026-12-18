<script setup>
import {ElButton,ElTag} from 'element-plus'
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
    <ElButton size="small" v-if="!overflow" :disabled="busy||!pageKeys.length||pageSelected===pageKeys.length" @click="emit('select-page')">全选当前页</ElButton>
    <ElButton size="small" v-if="allResults" :disabled="busy||!pageKeys.length" @click="emit('select-all')">全选当前搜索结果</ElButton>
    <ElButton size="small" v-if="pageSelected" :disabled="busy" @click="emit('deselect-page')">取消当前页选择</ElButton>
    <ElButton size="small" v-if="selected.length" :disabled="busy" @click="emit('clear')">清空选择</ElButton>
    <ElTag :type="selected.length?'primary':'info'" round>已选 {{selected.length}}<template v-if="Number.isFinite(limit)"> / {{limit}}</template></ElTag>
  </div>
</template>
