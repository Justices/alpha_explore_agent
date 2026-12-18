<script setup>
import {ElIcon} from 'element-plus'
import {Grid, TrendCharts, Coin, Reading, Histogram, Setting} from '@element-plus/icons-vue'

defineProps({name:{type:String,required:true}})
const icons={workspace:Grid,execution:TrendCharts,data:Coin,knowledge:Reading,results:Histogram,system:Setting}
</script>
<template>
  <ElIcon :size="18" aria-hidden="true"><component :is="icons[name]"/></ElIcon>
</template>
