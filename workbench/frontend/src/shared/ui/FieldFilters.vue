<script setup>
import { ElAlert, ElButton, ElCheckbox, ElDatePicker, ElInput, ElOption } from 'element-plus'
import 'element-plus/es/components/date-picker/style/css'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/checkbox/style/css'
import SelectField from './SelectField.vue'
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
    <SelectField label="Type" :model-value="modelValue.field_type||''" empty-label="全部类型"
      :disabled="disabled" @change="update('field_type',$event)">
      <ElOption v-for="kind in ['MATRIX','VECTOR','GROUP']" :key="kind" :value="kind" :label="kind" />
    </SelectField>
    <div v-for="[key,label,max,integer] in ranges" :key="key" class="field-filter-range">
      <span>{{label}}</span>
      <div>
        <ElInput type="number" min="0" :max="max" :step="integer?1:'any'" :aria-label="label+' 最小值'"
          :model-value="modelValue[key+'_min']??''" :disabled="disabled" placeholder="不限"
          @update:model-value="update(key+'_min',$event)" />
        <span>至</span>
        <ElInput type="number" min="0" :max="max" :step="integer?1:'any'" :aria-label="label+' 最大值'"
          :model-value="modelValue[key+'_max']??''" :disabled="disabled" placeholder="不限"
          @update:model-value="update(key+'_max',$event)" />
      </div>
    </div>
    <div class="field-filter-range field-filter-dates">
      <span>Date Created（美东时间）</span>
      <div>
        <ElDatePicker type="date" aria-label="Date Created 起始日期" placeholder="起始日期" value-format="YYYY-MM-DD"
          :model-value="modelValue.date_created_from" :disabled="disabled"
          @update:model-value="update('date_created_from',$event ?? '')" />
        <span>至</span>
        <ElDatePicker type="date" aria-label="Date Created 结束日期" placeholder="结束日期" value-format="YYYY-MM-DD"
          :model-value="modelValue.date_created_to" :disabled="disabled"
          @update:model-value="update('date_created_to',$event ?? '')" />
      </div>
    </div>
    <ElCheckbox :model-value="!!modelValue.theme" :disabled="disabled" @change="update('theme',$event)">Theme</ElCheckbox>
    <ElCheckbox :model-value="!!modelValue.underutilized" :disabled="disabled"
      @change="update('underutilized',$event)">Underutilized</ElCheckbox>
    <ElCheckbox v-if="allowPlatform" :model-value="!!modelValue.platform_filter" :disabled="disabled"
      @change="update('platform_filter',$event)">使用平台原生筛选（联网）</ElCheckbox>
    <ElButton :disabled="disabled" @click="emit('clear')">清空筛选</ElButton>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p class="muted field-filter-note">缺少相应数据的字段不会匹配已启用的条件。创建日期按美东时间计算，包含结束日。<template v-if="allowPlatform">平台筛选需要联网，点击查询后执行。</template></p>
  </div>
</template>
<style scoped>
.field-filter-grid{display:flex;align-items:flex-end;flex-wrap:wrap;gap:10px 14px;min-width:0;padding:10px 0}
.field-filter-grid .form-field{width:150px}
.field-filter-grid .el-checkbox{margin:0}
.field-filter-range{display:grid;gap:5px;font-size:13px;min-width:0;color:#c5d1df}
.field-filter-range>div{display:grid;align-items:center;gap:6px;grid-template-columns:minmax(0,100px) auto minmax(0,100px)}
.field-filter-dates>div{grid-template-columns:minmax(0,156px) auto minmax(0,156px)}
.field-filter-dates :deep(.el-date-editor){width:100%}
.field-filter-note{flex-basis:100%;font-size:12px;margin:0;overflow-wrap:anywhere}
@media(max-width:540px){
  .field-filter-dates>div{grid-template-columns:minmax(0,1fr)}
  .field-filter-range,.field-filter-grid .form-field{width:100%}
  .field-filter-range:not(.field-filter-dates)>div{grid-template-columns:minmax(0,1fr) auto minmax(0,1fr)}
}
</style>
