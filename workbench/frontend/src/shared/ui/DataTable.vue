<script setup>
import {computed,reactive,watch} from 'vue'
import TableColumnSettings from './TableColumnSettings.vue'
import {clearTablePreferences,loadTablePreferences,saveTablePreferences} from '../state/table-preferences.js'
const props=defineProps({
  columns:{type:Array,required:true},rows:{type:Array,required:true},
  rowKey:{type:[String,Function],default:'id'},layoutKey:{type:String,default:''},
  label:{type:String,required:true},stackOnMobile:Boolean
})
const defaultHidden=()=>props.columns.filter(col=>col.hiddenByDefault&&!col.required).map(col=>col.key)
const prefs=reactive(loadTablePreferences(props.layoutKey,props.columns,{hidden:defaultHidden(),widths:{}}))
const visible=computed(()=>props.columns.filter(col=>col.required||!prefs.hidden.includes(col.key)))
const identity=(row,index)=>typeof props.rowKey==='function'?props.rowKey(row,index):row[props.rowKey]??index
function toggle(col){
  if(col.required)return
  prefs.hidden=prefs.hidden.includes(col.key)?prefs.hidden.filter(key=>key!==col.key):[...prefs.hidden,col.key]
}
function width(col,value){
  if(value==null || value===''){delete prefs.widths[col.key];return}
  const number=Number(value)
  if(Number.isInteger(number)&&number>=80&&number<=800)prefs.widths[col.key]=number
}
function sizing(col){
  const size=prefs.widths[col.key]
  return Number.isInteger(size)&&size>=80&&size<=800?{'--column-width':size+'px'}:{}
}
function reset(){prefs.hidden=defaultHidden();prefs.widths={};clearTablePreferences(props.layoutKey)}
watch(()=>({hidden:[...prefs.hidden],widths:{...prefs.widths}}),value=>saveTablePreferences(props.layoutKey,props.columns,value),{deep:true})
</script>
<template>
  <div class="data-table" :class="{'stack-mobile':stackOnMobile}">
    <TableColumnSettings :columns="columns" :label="label" :visible-count="visible.length"
      :hidden="prefs.hidden" :widths="prefs.widths" @toggle="toggle" @width="width" @reset="reset" />
    <div class="scroll data-table-scroll" role="region" :aria-label="label" tabindex="0">
      <table :aria-label="label">
        <thead><tr><th v-for="col in visible" :key="col.key" scope="col" :style="sizing(col)">{{col.label}}</th></tr></thead>
        <tbody>
          <template v-for="(row,index) in rows" :key="identity(row,index)">
            <tr><td v-for="col in visible" :key="col.key" :class="col.class" :style="sizing(col)" :data-label="col.label">
              <div class="cell-value">
                <slot :name="'cell-'+col.key" :row="row" :index="index">{{row[col.key]??'—'}}</slot>
              </div>
            </td></tr>
            <tr v-if="$slots.detail" class="data-table-detail"><td :colspan="visible.length"><slot name="detail" :row="row" :index="index" /></td></tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>
<style scoped>
th[style],td[style]{min-width:var(--column-width);width:var(--column-width)}
.cell-value{display:contents}
.data-table-detail>td{padding-block:4px}
.data-table-detail>td>:deep(details){margin:0}
@media(max-width:680px){
  .stack-mobile .data-table-scroll{max-height:none;overscroll-behavior:auto}
  .stack-mobile :is(table,tbody){display:block}
  .stack-mobile thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  .stack-mobile tr{display:grid;gap:8px;padding:14px;border-top:1px solid var(--line)}
  .stack-mobile td{min-width:0;width:auto;padding:0;border:0;white-space:normal;overflow-wrap:anywhere}
  .stack-mobile td[data-label]{display:grid;grid-template-columns:minmax(80px,32%) minmax(0,1fr);align-items:center;gap:8px}
  .stack-mobile td[data-label]::before{content:attr(data-label);color:var(--muted);font:12px system-ui}
  .stack-mobile .cell-value{display:block;min-width:0}
  .stack-mobile .cell-value>:deep(details){margin:0}
  .stack-mobile .data-table-detail{display:block;padding-top:0;border-top:0}
  .stack-mobile .data-table-detail td{display:block}
}
</style>
