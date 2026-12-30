<script setup>
import { ElAlert, ElButton, ElEmpty, ElIcon, ElSkeleton } from 'element-plus'
import {watch} from 'vue'
import {Plus,DataBoard,DataAnalysis} from '@element-plus/icons-vue'
import 'element-plus/es/components/empty/style/css'
import 'element-plus/es/components/skeleton/style/css'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {readTaskPage} from '../../shared/api/research.js'
import {usePagedQuery} from '../../shared/state/usePagedQuery.js'
import {localTime} from '../../shared/ui/research-labels.js'
import CapacitySummary from '../../shared/ui/CapacitySummary.vue'
import TaskIdentity from '../research/TaskIdentity.vue'
import TaskState from '../research/TaskState.vue'

const store = useWorkbenchStore()
const {result,items,error,loading,refresh} = usePagedQuery(args=>readTaskPage({...args,page:1,pageSize:5}))
watch(()=>store.refreshVersion,()=>{if(!loading.value)refresh()})
</script>

<template>
  <nav class="quick-start" aria-label="常用操作">
    <RouterLink class="start" to="/research">
      <ElIcon aria-hidden="true"><Plus/></ElIcon>
      <strong>新建研究</strong><span>探索或优化 Alpha</span>
    </RouterLink>
    <RouterLink to="/data/fields">
      <ElIcon aria-hidden="true"><DataBoard/></ElIcon>
      <strong>查看字段画像</strong><span>查字段定义和六维诊断</span>
    </RouterLink>
    <RouterLink to="/results/simulations">
      <ElIcon aria-hidden="true"><DataAnalysis/></ElIcon>
      <strong>查看回测成果</strong><span>查 Alpha 指标与回测状态</span>
    </RouterLink>
  </nav>
  <ElAlert v-if="error" class="overview-error" type="error" :closable="false" show-icon title="任务和容量读取失败">
    {{result?'以下是上次读取的内容，可能已过期。':''}}{{error}}
    <ElButton text :disabled="loading" @click="refresh">重新读取</ElButton>
  </ElAlert>
  <div class="overview">
    <section class="panel recent">
      <div class="panel-head"><h2>最近更新的任务</h2>
        <RouterLink to="/tasks">全部任务<span v-if="result">（{{ result.total }}）</span></RouterLink>
      </div>
      <div v-if="loading&&!result" class="notice" role="status">正在读取任务…<ElSkeleton :rows="3" aria-hidden="true"/></div>
      <ElEmpty v-else-if="result&&!items.length" :image-size="70" description="还没有任务。可以先查看字段画像，或直接新建研究。"/>
      <RouterLink v-for="row in items" :key="row.task_id" :to="{name:'task-detail',params:{taskId:row.task_id}}" class="recent-row">
        <TaskIdentity :row="row" />
        <div>
          <TaskState :row="row" />
          <small class="muted" :title="row.updated_at || row.created_at">
            {{row.updated_at?'更新':'创建'}} {{localTime(row.updated_at||row.created_at)}}
          </small>
        </div>
      </RouterLink>
    </section>
    <section class="panel capacity">
      <div class="panel-head"><h2>回测容量</h2><RouterLink to="/system">管理队列</RouterLink></div>
      <CapacitySummary v-if="!error || result" :capacity="result?.slots" :loading="loading" />
    </section>
  </div>
</template>
<style scoped>
.quick-start,.overview{display:grid;gap:16px;align-items:start}
.quick-start{grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:22px}
.quick-start a,.recent-row{position:relative;display:grid;gap:4px;text-decoration:none;color:var(--text);padding:17px 40px 17px 19px}
.overview-error{margin-bottom:16px}
.quick-start .el-icon{grid-row:1/3;align-self:center;width:38px;height:38px;border-radius:10px;background:#203247;color:#a4c9f6;font-size:20px}
.quick-start .start .el-icon{background:#20534e;color:var(--teal)}
.quick-start a{grid-template-columns:auto minmax(0,1fr);column-gap:12px;border:1px solid var(--line);background:var(--panel);border-radius:12px;align-self:stretch}
.quick-start a::after,.recent-row::after{content:'›';position:absolute;right:18px;top:50%;transform:translateY(-50%);font-size:23px;color:var(--muted)}
.quick-start .start{background:#123735;border-color:#28635d}
.quick-start .start strong,.quick-start .start::after{color:var(--teal)}
.quick-start strong{font-size:16px}
.quick-start span,.capacity p{color:var(--muted);font-size:13px}
.quick-start a:hover,.recent-row:hover{background:#183038}
.overview{grid-template-columns:minmax(0,1fr) minmax(240px,27%)}
.recent-row{grid-template-columns:minmax(0,1fr) minmax(175px,42%);gap:10px;align-items:center;border-top:1px solid var(--line);padding-block:14px}
.recent-row:focus-visible{outline-offset:-3px}
.recent-row small{display:block;margin-top:3px}
@media(max-width:1030px){.overview{grid-template-columns:1fr;gap:0}}
@media(max-width:900px){.quick-start a{grid-template-columns:1fr}.quick-start .el-icon{display:none}}
@media(max-width:680px){.quick-start{gap:7px;margin-bottom:12px}.quick-start a{padding:10px 3px;text-align:center}.quick-start strong{font-size:13px}.quick-start span,.quick-start a::after{display:none}.recent-row{grid-template-columns:1fr}.recent-row small{margin-top:0}.recent-row>div:last-child{display:flex;gap:8px;flex-wrap:wrap;align-items:center}}
</style>
