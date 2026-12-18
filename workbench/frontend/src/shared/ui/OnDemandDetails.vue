<script setup>
import {ref} from 'vue'
defineProps({label:{type:String,required:true}})
const open=ref(false)
</script>
<template>
  <details @toggle="open=$event.target.open">
    <summary>{{label}}</summary>
    <slot v-if="open"/>
  </details>
</template>
