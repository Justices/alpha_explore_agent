<script setup>
import { computed } from 'vue'

const props = defineProps({ slots: { type: Array, required: true } })
const labels = { submitted: '回测中', unconfirmed: '待核对', idle: '空闲', unallocated: '未分配', unavailable: '暂无观测' }
const kind = { diagnostic: '字段诊断', super: 'Super' }
const uncertain = computed(() => props.slots.some(slot => slot.state === 'unconfirmed'))
</script>

<template>
  <section class="slot-block" aria-label="回测槽位">
    <div class="slot-heading">
      <h3 title="槽位按本任务的占用记录编号">回测槽位</h3>
      <span v-if="uncertain" class="warn-text">待核对的请求仍占用槽位</span>
      <span v-else-if="slots.some(s=>s.state==='submitted')" class="muted">回测中表示已收到提交回执，等待读回</span>
    </div>
    <ul class="slots">
      <li v-for="slot in slots" :key="slot.number" :class="slot.state" :aria-label="'槽位 '+slot.number">
        <div class="slot-info">
          <span class="name">槽位 {{slot.number}}</span>
          <span class="state">{{labels[slot.state] || '暂无观测'}}</span>
        </div>
        <div class="work">
          <span class="subject" v-if="slot.dataset_id || kind[slot.kind]">
            {{[slot.dataset_id,kind[slot.kind]].filter(Boolean).join(' · ')}}
          </span>
          <span class="muted" v-else>{{slot.state==='idle'?'等待任务':slot.state==='unallocated'?'未占用':'—'}}</span>
          <span class="size" v-if="slot.expressions!=null">
            <small v-if="slot.state==='unconfirmed'">请求 </small><strong>{{slot.expressions}}</strong> 条
          </span>
          <span class="muted" v-else-if="slot.state==='unconfirmed'">条数未知</span>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.slot-block{margin:0 17px 16px;container-type:inline-size}
.slot-heading,.slot-info,.work{display:flex;align-items:center;justify-content:space-between;gap:8px}
.slot-heading{flex-wrap:wrap;margin-bottom:9px;font-size:12px}
h3{font-size:14px;margin:0}
.slots{list-style:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(212px,100%),1fr));gap:9px;margin:0;padding:0}
li{padding:10px 14px 11px;background:var(--bg);border:1px solid var(--line);border-radius:9px;color:var(--muted);min-width:0}
.name,.state{font-size:12px}
.name{font-variant-numeric:tabular-nums}
.state{display:inline-flex;align-items:center;gap:6px}
.state:before{content:'';width:7px;height:7px;border-radius:50%;background:currentColor}
.work{min-height:28px;font-size:13px;margin-top:3px}
.subject{font-size:14px;overflow-wrap:anywhere;color:var(--text);font-weight:600}
.size{white-space:nowrap;font-size:12px}
.size strong{font-size:19px;line-height:1.2;font-variant-numeric:tabular-nums}
.submitted{background:#10232c;border-color:#25514f}
.submitted .size,.submitted .state{color:var(--teal)}
.unconfirmed{border-color:#624f32;background:#211f1c}
.unconfirmed .state,.unconfirmed .size{color:#f4ca79}
@container (min-width:950px){.slots:has(li:nth-child(5)){grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:620px){.slot-block{margin:0 12px 12px}li{padding:8px 12px}}
</style>
