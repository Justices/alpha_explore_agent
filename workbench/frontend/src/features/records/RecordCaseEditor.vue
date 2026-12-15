<script setup>
import { computed, reactive, watch } from 'vue'
import StatePanel from '../../shared/ui/StatePanel.vue'

const props=defineProps({caseRecord:{type:Object,required:true}})
const emit=defineEmits(['save','cancel'])
const phases={scope:'范围验证',hypothesis:'假设与构建',simulation:'回测证据',review:'审核',closed:'复盘归档'}
const workflows={regular:'Regular Alpha',super:'Super Alpha',optimization:'指定 Alpha 优化'}
const form=reactive({})
const historyPreview=computed(()=>Array.isArray(props.caseRecord.history)?props.caseRecord.history.slice(-20):[])
function reset(){
  Object.assign(form,{
    name:props.caseRecord.name||'',
    phase:props.caseRecord.phase||'scope',
    region:props.caseRecord.region||'',
    objective:props.caseRecord.objective||'',
    scopeEvidence:props.caseRecord.scopeEvidence||'',
    coverage:props.caseRecord.coverage||'',
    budget:props.caseRecord.budget||'',
    sourceType:props.caseRecord.sourceType||'',
    sourceSnapshot:props.caseRecord.sourceSnapshot||''
  })
}
watch(()=>props.caseRecord,reset,{immediate:true})
function submit(){
  if(!String(form.name||'').trim())return
  emit('save',{...form})
}
function formatTime(value){
  const date=new Date(value)
  return Number.isNaN(date.getTime())?String(value):date.toLocaleString('zh-CN')
}
</script>

<template>
  <StatePanel title="编辑手工研究任务" :error="''" :loading="false" :empty="false">
    <p class="notice">仅编辑手工记录。工作流、已锁定研究范围、创建时硬约束不会被此表单改写；阶段变化会追加历史，不覆盖旧记录。此操作不会修改 Agent 任务或启动 Simulation。</p>
    <form class="form-grid record-case-editor" @submit.prevent="submit">
      <label>任务名称<input v-model="form.name" required maxlength="200" /></label>
      <label>工作流<input :value="workflows[caseRecord.workflow]||caseRecord.workflow" readonly /></label>
      <label>Region
        <input v-if="caseRecord.region" :value="caseRecord.region" readonly />
        <input v-else v-model="form.region" :required="caseRecord.workflow!=='optimization'" placeholder="例如 USA" />
      </label>
      <template v-if="caseRecord.workflow==='regular'">
        <label>Dataset（创建时锁定）<textarea :value="caseRecord.dataset||'未指定'" rows="2" readonly /></label>
        <label>Category（创建时锁定）<input :value="caseRecord.category||'未指定'" readonly /></label>
        <label>Delay（创建时锁定）<input :value="caseRecord.delay??'未记录'" readonly /></label>
        <label>Universe（创建时锁定）<input :value="caseRecord.universe||'未指定'" readonly /></label>
        <label>PPA Profile（创建时锁定）<input :value="caseRecord.ppa===true?'已启用':caseRecord.ppa===false?'普通 Regular':'未记录'" readonly /></label>
      </template>
      <label v-else-if="caseRecord.workflow==='super'">Super Delay（创建时锁定）<input :value="caseRecord.delay??'未指定'" readonly /></label>
      <label>研究阶段
        <select v-model="form.phase" required>
          <option v-for="(label,key) in phases" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
      <template v-if="caseRecord.workflow==='optimization'">
        <label>来源 Alpha ID<input :value="caseRecord.sourceId||''" readonly /></label>
        <label>来源类型
          <select v-model="form.sourceType"><option value="">未记录</option><option value="regular">Regular</option><option value="super">Super</option></select>
        </label>
        <label class="full">来源快照引用<textarea v-model="form.sourceSnapshot" rows="2" /></label>
      </template>
      <label class="full">研究目标
        <textarea v-model="form.objective" rows="2" :readonly="Boolean(caseRecord.objective?.trim())" />
        <span v-if="caseRecord.objective?.trim()" class="muted">已有研究目标为创建时记录，保持只读。</span>
      </label>
      <label class="full">额外硬约束（创建时锁定）
        <textarea :value="caseRecord.constraints||''" rows="2" readonly />
      </label>
      <label class="full">平台范围证据 / Dataset 选择理由<textarea v-model="form.scopeEvidence" rows="3" /></label>
      <label class="full">有效组合、已探索、未探索与未解决项<textarea v-model="form.coverage" rows="3" /></label>
      <label class="full">预算、已消耗与停止原因<textarea v-model="form.budget" rows="3" /></label>
      <div class="full record-history">
        <strong>阶段历史（只追加，不可编辑）</strong>
        <ol v-if="caseRecord.history?.length">
          <li v-for="(item,index) in historyPreview" :key="index">{{ phases[item.phase]||item.phase }} · {{ formatTime(item.at) }}</li>
        </ol>
        <p v-else class="muted">暂无阶段变更历史。</p>
      </div>
      <div class="actions full">
        <button type="submit" class="primary">保存研究任务</button>
        <button type="button" @click="emit('cancel')">取消</button>
      </div>
    </form>
  </StatePanel>
</template>
