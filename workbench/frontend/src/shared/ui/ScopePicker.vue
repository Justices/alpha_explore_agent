<script setup>
import { computed } from 'vue'
import {ElOption,ElSelect} from 'element-plus'
import 'element-plus/es/components/select/style/css'
import { regions, delays, universes, changeScope } from '../catalog/scope.js'
const props=defineProps({
  scopes:{type:Array,default:()=>[]},
  modelValue:{type:Object,required:true},
  disabled:{type:Boolean,default:false}
})
const emit=defineEmits(['update:modelValue'])
const regionOptions=computed(()=>regions(props.scopes))
const delayOptions=computed(()=>delays(props.scopes,props.modelValue.region))
const universeOptions=computed(()=>universes(props.scopes,props.modelValue.region,props.modelValue.delay))
function update(field,value){emit('update:modelValue',changeScope(props.modelValue,field,value))}
</script>
<template>
  <div class="catalog-scope" role="group" aria-label="研究范围">
    <div class="scope-dimension">
      <span>地区 Region</span>
      <ElSelect aria-label="Region" :model-value="modelValue.region" filterable clearable
        placeholder="选择地区" :disabled="disabled" value-on-clear=""
        @update:model-value="update('region',$event)">
        <ElOption v-for="region in regionOptions" :key="region" :value="region" :label="region"/>
      </ElSelect>
    </div>
    <div class="scope-dimension">
      <span>延迟 Delay</span>
      <ElSelect aria-label="Delay" :model-value="String(modelValue.delay??'')" clearable
        placeholder="选择延迟" :disabled="disabled || !modelValue.region" value-on-clear=""
        @update:model-value="update('delay',$event)">
        <ElOption v-for="delay in delayOptions" :key="delay" :value="String(delay)" :label="'D'+delay"/>
      </ElSelect>
    </div>
    <div class="scope-dimension">
      <span>股票池 Universe</span>
      <ElSelect aria-label="Universe" :model-value="modelValue.universe" filterable clearable
        placeholder="选择股票池" :disabled="disabled || modelValue.delay==='' || modelValue.delay==null" value-on-clear=""
        @update:model-value="update('universe',$event)">
        <ElOption v-for="universe in universeOptions" :key="universe" :value="universe" :label="universe"/>
      </ElSelect>
    </div>
  </div>
</template>
<style scoped>
.catalog-scope{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;max-width:760px;padding:10px 17px 16px}
.scope-dimension{display:grid;gap:6px;min-width:0;color:#c5d1df;font-size:13px}
@media(max-width:640px){.catalog-scope{grid-template-columns:minmax(0,1fr)}}
</style>
