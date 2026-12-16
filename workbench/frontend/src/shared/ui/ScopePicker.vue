<script setup>
import { computed } from 'vue'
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
  <div class="catalog-scope">
    <label>Region
      <select aria-label="Region" :value="modelValue.region" :disabled="disabled" @change="update('region',$event.target.value)">
        <option value="">请选择平台 Region</option>
        <option v-for="x in regionOptions" :key="x" :value="x">{{ x }}</option>
      </select>
    </label>
    <label>Delay
      <select aria-label="Delay" :value="modelValue.delay" :disabled="disabled || !modelValue.region" @change="update('delay',$event.target.value)">
        <option value="">请选择平台 Delay</option>
        <option v-for="x in delayOptions" :key="x" :value="String(x)">D{{ x }}</option>
      </select>
    </label>
    <label>Universe
      <select aria-label="Universe" :value="modelValue.universe" :disabled="disabled || modelValue.delay===''" @change="update('universe',$event.target.value)">
        <option value="">请选择平台 Universe</option>
        <option v-for="x in universeOptions" :key="x" :value="x">{{ x }}</option>
      </select>
    </label>
  </div>
</template>
