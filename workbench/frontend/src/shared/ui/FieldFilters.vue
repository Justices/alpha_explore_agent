<script setup>
import {computed} from 'vue'
import {validateFieldFilters} from '../catalog/field-filters.js'
const props=defineProps({modelValue:{type:Object,default:()=>({})},disabled:Boolean,allowPlatform:Boolean})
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
    <div class="field-filter-range field-filter-dates"><span>Date Created（美东时间）</span><div><input type="date" aria-label="Date Created 起始日期" :value="modelValue.date_created_from||''" :disabled="disabled" @input="update('date_created_from',$event.target.value)"/><span>至</span><input type="date" aria-label="Date Created 结束日期" :value="modelValue.date_created_to||''" :disabled="disabled" @input="update('date_created_to',$event.target.value)"/></div></div>
    <div class="field-filter-flags"><label><input type="checkbox" :checked="!!modelValue.theme" :disabled="disabled" @change="update('theme',$event.target.checked)"/>Theme</label><label><input type="checkbox" :checked="!!modelValue.underutilized" :disabled="disabled" @change="update('underutilized',$event.target.checked)"/>Underutilized</label></div>
    <label v-if="allowPlatform" class="field-filter-platform"><input type="checkbox" :checked="!!modelValue.platform_filter" :disabled="disabled" @change="update('platform_filter',$event.target.checked)"/>使用平台原生筛选（联网）</label>
    <button type="button" :disabled="disabled" @click="emit('clear')">清空筛选</button>
    <p v-if="error" class="error field-filter-note" role="alert">{{error}}</p>
    <p class="muted field-filter-note">筛选完整目录快照后分页；缺少对应元数据的字段不满足启用的条件。Themes 使用原始数组（空数组为无），Underutilized 使用布尔标记，Date Created 使用 dateCreated；美东自然日，结束日期转换为次日零点上限。平台原生筛选须显式查询，结果单独缓存；本地模式不推断缺失标记。</p>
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
 .field-filter-platform{display:flex!important;align-items:center;gap:6px}
.field-filter-note{flex-basis:100%;font-size:12px;margin:0;overflow-wrap:anywhere}
</style>
