<script setup>
import {computed,reactive,onUnmounted} from 'vue'
import {recallQuery,rememberQuery} from '../state/query-memory.js'
const props=defineProps({
  columns:{type:Array,required:true},rows:{type:Array,required:true},
  rowKey:{type:[String,Function],default:'id'},layoutKey:{type:String,default:''},
  label:{type:String,required:true},stackOnMobile:Boolean
})
const defaultHidden=()=>props.columns.filter(col=>col.hiddenByDefault&&!col.required).map(col=>col.key)
const prefs=reactive(recallQuery(props.layoutKey?'table:'+props.layoutKey:'',{hidden:defaultHidden(),widths:{}}))
const visible=computed(()=>props.columns.filter(col=>col.required||!prefs.hidden.includes(col.key)))
const identity=(row,index)=>typeof props.rowKey==='function'?props.rowKey(row,index):row[props.rowKey]??index
function toggle(col){
  if(col.required)return
  prefs.hidden=prefs.hidden.includes(col.key)?prefs.hidden.filter(key=>key!==col.key):[...prefs.hidden,col.key]
}
function width(col,value){
  if(value===''){delete prefs.widths[col.key];return}
  const number=Number(value)
  if(Number.isInteger(number)&&number>=80&&number<=800)prefs.widths[col.key]=number
}
function sizing(col){
  const size=prefs.widths[col.key]
  return Number.isInteger(size)&&size>=80&&size<=800?{minWidth:size+'px',width:size+'px'}:{}
}
function reset(){prefs.hidden=defaultHidden();prefs.widths={}}
onUnmounted(()=>rememberQuery(props.layoutKey?'table:'+props.layoutKey:'',prefs))
</script>
<template>
  <div class="data-table" :class="{'stack-mobile':stackOnMobile}">
    <details class="table-settings">
      <summary>列设置 · {{visible.length}}/{{columns.length}}</summary>
      <div class="table-column-settings">
        <div v-for="col in columns" :key="col.key" class="table-column-setting">
          <label><input type="checkbox" :checked="col.required||!prefs.hidden.includes(col.key)" :disabled="col.required" @change="toggle(col)" />{{col.label}}</label>
          <label>列宽(px)<input :aria-label="col.label+' 列宽'" type="number" min="80" max="800" step="10" :value="prefs.widths[col.key]??''" placeholder="自动" @change="width(col,$event.target.value)" /></label>
        </div>
        <button type="button" @click="reset">恢复默认列</button>
      </div>
    </details>
    <div class="scroll data-table-scroll" role="region" :aria-label="label" tabindex="0">
      <table :aria-label="label">
        <thead><tr><th v-for="col in visible" :key="col.key" scope="col" :style="sizing(col)">{{col.label}}</th></tr></thead>
        <tbody>
          <template v-for="(row,index) in rows" :key="identity(row,index)">
            <tr><td v-for="col in visible" :key="col.key" :class="col.class" :style="sizing(col)" :data-label="col.label">
              <slot :name="'cell-'+col.key" :row="row" :index="index">{{row[col.key]??'—'}}</slot>
            </td></tr>
            <tr v-if="$slots.detail" class="data-table-detail"><td :colspan="visible.length"><slot name="detail" :row="row" :index="index" /></td></tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>
<style scoped>
@media(max-width:680px){
  .stack-mobile .data-table-scroll{max-height:none;overscroll-behavior:auto}
  .stack-mobile :is(table,tbody){display:block}
  .stack-mobile thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  .stack-mobile tr{display:grid;gap:8px;padding:14px;border-top:1px solid var(--line)}
  .stack-mobile td{display:grid;grid-template-columns:105px minmax(0,1fr);align-items:center;gap:6px;padding:0;border:0;white-space:normal;overflow-wrap:anywhere}
  .stack-mobile td::before{content:attr(data-label);color:var(--muted);font:12px system-ui}
  .stack-mobile td>:deep(:not(:first-child)){grid-column:2}
  .stack-mobile td>:deep(input[type=checkbox]){justify-self:start}
}
</style>
