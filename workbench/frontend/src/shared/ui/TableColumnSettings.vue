<script setup>
import {ref} from 'vue'
import {ElButton,ElCheckbox,ElDrawer,ElInputNumber} from 'element-plus'
import {Operation} from '@element-plus/icons-vue'
import 'element-plus/es/components/checkbox/style/css'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/input-number/style/css'

defineProps({
  columns:{type:Array,required:true}, label:{type:String,required:true},
  visibleCount:{type:Number,required:true}, hidden:{type:Array,required:true},
  widths:{type:Object,required:true}
})
const emit=defineEmits(['toggle','width','reset'])
const open=ref(false)
</script>

<template>
  <div class="table-settings">
    <ElButton :icon="Operation" text size="small" aria-haspopup="dialog" :aria-expanded="open" @click="open=true">
      列设置 · {{visibleCount}}/{{columns.length}}
    </ElButton>
    <ElDrawer v-model="open" append-to-body destroy-on-close size="min(420px, 100vw)"
      :title="label+' · 列设置'" class="column-drawer">
      <p>设置立即生效。必需列始终显示，清空宽度可自动适配。</p>
      <div class="column-option muted"><span>显示列</span><span>宽度（像素）</span></div>
      <div v-for="col in columns" :key="col.key" class="column-option">
        <ElCheckbox :model-value="col.required || !hidden.includes(col.key)"
          :disabled="!!col.required" @change="emit('toggle',col)">{{col.label}}</ElCheckbox>
        <ElInputNumber :model-value="widths[col.key]??null" :aria-label="col.label+' 列宽'"
          :disabled="!col.required && hidden.includes(col.key)" :min="80" :max="800" :step="10"
          :precision="0" :value-on-clear="null" placeholder="自动" controls-position="right"
          @change="emit('width',col,$event)"/>
      </div>
      <template #footer>
        <ElButton @click="emit('reset')">恢复默认列</ElButton>
        <ElButton type="primary" @click="open=false">完成</ElButton>
      </template>
    </ElDrawer>
  </div>
</template>

<style scoped>
.table-settings{display:flex;justify-content:flex-end;padding:0 14px 6px}
.column-option{display:grid;grid-template-columns:minmax(0,1fr) 116px;align-items:center;gap:14px;padding:10px 0;border-bottom:1px solid var(--line)}
.column-option.muted{font-size:13px;margin-top:10px}
.column-option .el-checkbox{white-space:normal;height:auto;min-width:0;overflow-wrap:anywhere}
.column-option .el-input-number{width:100%}
</style>
