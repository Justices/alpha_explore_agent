<script setup>
defineProps({name:{type:String,required:true}})
const paths = {
  workspace:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  execution:'M3 18l6-7 4 4 8-10 M15 5h6v6',
  data:'M3 6l9-4 9 4-9 4z M3 11l9 4 9-4 M3 16l9 4 9-4',
  knowledge:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5Q17 3 12 6v14',
  results:'M3 3v18h18 M8 16v-6 M13 16V5 M18 16v-4',
  system:'M3 7h4m5 0h9M3 17h9m5 0h4 M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M17 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0'
}
</script>
<template>
  <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round">
    <path :d="paths[name]"/>
  </svg>
</template>
