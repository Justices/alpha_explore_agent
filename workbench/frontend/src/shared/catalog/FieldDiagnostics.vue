<script setup>
import { ElButton } from 'element-plus'
import OnDemandDetails from '../ui/OnDemandDetails.vue'
import {computed, nextTick, ref, watch} from 'vue'
import {countText, reasonText, scopeLabels, statusText, summarizeField, timeText} from './field-diagnostics.js'
import DiagnosticFill from './DiagnosticFill.vue'
import './field-diagnostics.css'

const props=defineProps({row:{type:Object,required:true}, scope:Object})
const dialog=ref(null), expanded=ref(false)
const fieldId=computed(()=>props.row.field_id??props.row.id)
const data=computed(()=>summarizeField(props.row))
const scopeInfo=computed(()=>scopeLabels(props.row,props.scope))
const sides=[{key:'long',label:'多头计数'},{key:'short',label:'空头计数'}]
const skipped=computed(()=>Object.entries(props.row.batch_skipped??{}))
async function show(){
  expanded.value=true
  await nextTick()
  dialog.value?.showModal()
}
function close(){
  dialog.value?.close()
  expanded.value=false
}
watch(()=>props.row,close)
</script>

<template>
  <ElButton class="fd-trigger" aria-haspopup="dialog"
          :aria-label="'查看六维诊断 '+fieldId" @click="show">
    <span>查看诊断 <span aria-hidden="true">↗</span></span>
    <small>{{ data.measured }} / 6 维有计数</small>
    <small v-if="data.coverage!=='未知'">目录覆盖 {{data.coverage}}</small>
    <small v-if="row.profile_status==='STALE'" class="fd-stale">画像已过期</small>
  </ElButton>
  <Teleport to="body">
    <dialog v-if="expanded" ref="dialog" class="fd-dialog" :aria-label="fieldId+' 六维诊断'"
            @close="expanded=false">
      <div class="fd-head">
        <div>
          <div class="fd-kicker">
            <strong>六维诊断</strong><span>{{row.dataset_id || 'Dataset 未记录'}}</span>
            <span>{{scopeInfo.location}}</span><span v-if="row.type">{{row.type}}</span>
          </div>
          <h2>{{fieldId}}</h2>
        </div>
        <ElButton class="fd-close" autofocus aria-label="关闭六维诊断" @click="close">关闭 <span aria-hidden="true">×</span></ElButton>
      </div>
      <div class="fd-content">
        <p v-if="row.description" class="fd-description">{{row.description}}</p>
        <p v-if="row.profile_status==='STALE'" class="fd-warning">本地画像已过期，下方保留历史结果。请核对每条观测的时间。</p>
        <div class="fd-summary">
          <span><b>{{data.measured}} / 6</b> 维有探针计数</span>
          <span><b>{{data.observationCount}}</b> 条计数记录</span>
          <span><b>{{data.catalogOnly}}</b> 维仅有目录数据</span>
          <span v-if="data.vectorAverage">探针取<b>向量均值</b></span>
          <span v-for="item in scopeInfo.settings.slice(0,2)" :key="item.name">{{item.name}} <b>{{item.value}}</b></span>
        </div>
        <DiagnosticFill v-if="row.diagnostic_progress" :row="row" :scope="scope"/>
        <p v-else-if="row.diagnostic_progress===null" class="fd-warning">当前字段定义无法核验，请刷新字段目录后再补测。</p>
        <p v-else class="fd-warning">当前工作台服务未提供补测信息。若刚更新了版本，请等运行中的任务结束后重启工作台服务。</p>
        <p v-if="data.observationCount" class="fd-intro">
          <strong>如何读数</strong> 多头和空头是诊断组合的持仓计数，不能当作原始样本数或占比。条形长度仅在同一维度内按计数比较。
        </p>
        <p v-else class="fd-intro">当前没有可核对的探针计数。目录值单独列出，缺失项保留为未知。</p>
        <div class="fd-grid">
          <section v-for="(part,index) in data.parts" :key="part.key" class="fd-dimension" :aria-label="part.name">
            <div class="fd-title">
              <span class="fd-index">0{{index+1}}</span>
              <h3>{{part.name}}</h3>
              <span class="fd-badge" :data-tone="part.tone">{{part.status}}</span>
            </div>
            <dl v-if="part.facts.length" class="fd-facts">
              <div v-for="fact in part.facts" :key="fact.name">
                <dt>目录 · {{fact.name}}</dt><dd>{{fact.value}}</dd>
              </div>
            </dl>
            <table v-if="part.observations.length" class="fd-counts" :aria-label="part.name+'探针计数'">
              <thead><tr><th scope="col">探针条件</th>
                <th v-for="side in sides" :key="side.key" scope="col" :class="'fd-'+side.key">{{side.label}}</th>
              </tr></thead>
              <tbody>
                <tr v-for="(observation,i) in part.observations" :key="i">
                  <th scope="row">{{observation.condition}}</th>
                  <td v-for="side in sides" :key="side.key" :class="'fd-'+side.key">
                    {{countText(observation[side.key])}}
                    <span v-if="observation.measured" class="fd-track" aria-hidden="true">
                      <span :style="{width:(part.scale?observation[side.key]/part.scale*100:0)+'%'}"></span>
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-if="!part.facts.length&&!part.observations.length&&!part.warnings.length" class="fd-empty">暂无可用的目录值或探针观测</p>
            <p v-for="reason in part.warnings" :key="reason" class="fd-warning">{{reason}}</p>
            <p class="fd-note">{{part.note}}</p>
            <OnDemandDetails v-if="part.observations.length" class="fd-sources" :label="'观测依据 · '+part.observations.length+' 条'">
              <div v-for="(obs,i) in part.observations" :key="i" class="fd-source">
                <strong>{{obs.condition}} · {{obs.status}}</strong>
                <div>{{obs.time}} · {{obs.adapter}}</div>
                <div v-if="obs.basis">{{obs.basis}}</div>
                <div>观测指纹 <code>{{obs.digest||'未记录'}}</code></div>
              </div>
            </OnDemandDetails>
          </section>
        </div>
        <OnDemandDetails class="fd-context" :label="'核对诊断设置与'+(row.batch_id?'批次证据':'画像版本')">
          <dl class="fd-settings">
            <div v-for="item in scopeInfo.settings" :key="item.name"><dt>{{item.name}}</dt><dd>{{item.value}}</dd></div>
          </dl>
          <p v-if="!scopeInfo.settings.length">未提供诊断设置。</p>
          <p v-if="row.profile_observed_at">画像记录时间 {{timeText(row.profile_observed_at)}}</p>
          <p v-if="row.batch_id">诊断批次 <code>{{row.batch_id}}</code></p>
          <p v-if="row.batch_id">全批次新增 {{countText(row.batch_new_probes)}} 条探针，复用 {{countText(row.batch_reused_probes)}} 条。以上数量覆盖批次内所有字段。</p>
          <ul v-if="skipped.length"><li v-for="[code,n] in skipped" :key="code">{{reasonText(code)}} · {{countText(n)}} 条</li></ul>
          <p>{{row.batch_id?'批次画像':'字段画像'}} SHA-256 <code>{{row.profile_sha256||'未记录'}}</code></p>
        </OnDemandDetails>
      </div>
    </dialog>
  </Teleport>
</template>
