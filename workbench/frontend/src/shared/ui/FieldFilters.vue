<script setup>
import {computed} from 'vue'
import {validateFieldFilters} from '../catalog/field-filters.js'
const props=defineProps({modelValue:{type:Object,default:()=>({})},disabled:Boolean})
const emit=defineEmits(['update:modelValue','clear'])
const ranges=[['coverage','Instrument Coverage (%)',100,false],['date_coverage','Date Coverage (%)',100,false],['alpha_count','Alphas',undefined,true]]
const error=computed(()=>validateFieldFilters(props.modelValue))
function update(key,value){emit('update:modelValue',{...props.modelValue,[key]:value})}
</script>
<template>
  <div class="field-filter-grid" role="group" aria-label="平台字段筛选条件">
    <label>Type<select :value="modelValue.field_type||''" :disabled="disabled" @change="update('field_type',$event.target.value)"><option value="">全部类型</option><option v-for="kind in ['MATRIX','VECTOR','GROUP']" :key="kind">{{kind}}</option></select></label>
    <div v-for="[key,label,max,integer] in ranges" :key="key" class="field-filter-range">
      <span>{{label}}</span>
      <div><input type="number" min="0" :max="max" :step="integer?1:'any'" :aria-label="label+' 最小值'" :value="modelValue[key+'_min']??''" :disabled="disabled" placeholder="不限" @input="update(key+'_min',$event.target.value)"/><span>至</span><input type="number" min="0" :max="max" :step="integer?1:'any'" :aria-label="label+' 最大值'" :value="modelValue[key+'_max']??''" :disabled="disabled" placeholder="不限" @input="update(key+'_max',$event.target.value)"/></div>
    </div>
    <div class="field-filter-range field-filter-dates"><span>Date added（美东时间）</span><div><input type="date" aria-label="Date added 起始日期" :value="modelValue.date_added_from||''" :disabled="disabled" @input="update('date_added_from',$event.target.value)"/><span>至</span><input type="date" aria-label="Date added 结束日期" :value="modelValue.date_added_to||''" :disabled="disabled" @input="update('date_added_to',$event.target.value)"/></div></div>
    <div class="field-filter-flags"><label><input type="checkbox" :checked="!!modelValue.theme" :disabled="disabled" @change="update('theme',$event.target.checked)"/>Theme</label><label><input type="checkbox" :checked="!!modelValue.underutilized" :disabled="disabled" @change="update('underutilized',$event.target.checked)"/>Underutilized</label></div>
    <button type="button" :disabled="disabled" @click="emit('clear')">清空筛选</button>
    <p v-if="error" class="error field-filter-note" role="alert">{{error}}</p>
    <p class="muted field-filter-note">筛选完整目录快照后分页；缺少对应元数据的字段不满足启用的条件。Theme、Underutilized 仅使用平台明确返回的布尔标记，Date added 仅使用 dateCreated；日期上下限按美东时间 00:00（含边界）比较，不使用缓存时间。</p>
  </div>
</template>
<style scoped>
.field-filter-grid{display:flex;align-items:flex-end;flex-wrap:wrap;gap:10px 14px;min-width:0;padding:10px 0}
.field-filter-grid>label,.field-filter-range{display:grid;gap:5px;font-size:12px;min-width:0;color:var(--muted)}
.field-filter-grid select,.field-filter-grid input:not([type=checkbox]){border:1px solid var(--line);border-radius:7px;background:#0e1725;color:var(--text);padding:7px;min-height:34px;font:inherit;min-width:0}
.field-filter-range>div,.field-filter-flags{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.field-filter-range input[type=number]{width:94px}
.field-filter-dates input{max-width:155px}
.field-filter-flags label{display:flex;align-items:center;gap:6px;white-space:nowrap}
.field-filter-flags input{width:auto!important;min-height:0!important}
.field-filter-note{flex-basis:100%;font-size:12px;margin:0;overflow-wrap:anywhere}
</style>
