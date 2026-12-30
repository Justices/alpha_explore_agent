<script setup>
import { computed } from 'vue'
import { ElAlert, ElTag } from 'element-plus'

const props = defineProps({ capacity: Object, loading: Boolean })

// The server applies account stops, evidence checks and reservations before reporting availability.
const limit = computed(() => props.capacity?.limit)
const available = computed(() => props.capacity?.capacity_valid === false ? null : props.capacity?.available)
const showSlots = computed(() =>
  Number.isInteger(limit.value) && limit.value > 0 && limit.value <= 8 &&
  Number.isInteger(available.value) && available.value >= 0 && available.value <= limit.value
)
</script>

<template>
  <p v-if="loading && !capacity" role="status" class="notice">正在读取回测容量…</p>
  <p v-else-if="!capacity" class="notice">暂时无法获取回测容量。</p>
  <template v-else>
    <ElAlert v-if="capacity.capacity_valid === false" type="warning" :closable="false" show-icon
      title="账号容量依据异常或已超额，暂停新预约。请核对外部预约和未决请求。"/>
    <ElAlert v-else-if="capacity.reconciled === false" type="warning" :closable="false" show-icon
      title="全账号占用尚未核清。新回测可排队，暂不发送至 BRAIN。"/>
    <div class="capacity-summary">
      <div class="balance">
        <span>可分配槽位</span>
        <div class="amount"><strong>{{ available ?? '未知' }}</strong> / {{ limit ?? '未知' }}</div>
        <div v-if="showSlots" class="segments" aria-hidden="true">
          <i v-for="n in limit" :key="n" :class="{ free:n <= available }"></i>
        </div>
      </div>
      <dl>
        <dt>本库占用</dt><dd>{{ capacity.managed_occupied ?? '未知' }}</dd>
        <dt>其他客户端预约</dt><dd>{{ capacity.external_occupied ?? '未知' }}</dd>
        <dt>排队任务</dt><dd>{{ capacity.queued ?? '未知' }}</dd>
        <dt>任务队列</dt>
        <dd>
          <ElTag v-if="capacity.queue_paused === true" type="warning" round>已暂停</ElTag>
          <ElTag v-else-if="capacity.queue_paused === false" type="info" round>未暂停</ElTag>
          <span v-else>未知</span>
        </dd>
      </dl>
    </div>
  </template>
</template>

<style scoped>
.capacity-summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:18px 32px;align-items:center;margin:0 17px 18px;font-variant-numeric:tabular-nums}
.balance,dt{color:var(--muted)}
.amount{margin:5px 0 10px}
.amount strong{color:var(--text);font-size:32px;font-weight:600}
.segments{display:flex;gap:4px}
.segments i{height:7px;border-radius:3px;flex:1;background:var(--line)}
.segments .free{background:var(--teal)}
dl{display:grid;grid-template-columns:1fr auto;gap:10px;align-items:center;margin:0}
dd{margin:0;text-align:right}
</style>
