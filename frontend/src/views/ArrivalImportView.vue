<template>
  <section class="page" data-testid="arrival-import-view">
    <header class="page-head">
      <div>
        <h2>展品到场安排导入</h2>
        <p class="page-desc">
          用运输单和布展场次定位排期，按预计到场时间匹配卸货时段；每行必须唯一命中，
          重传同一行只更新原名额，调度回执可随时重新打开和导出。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-board" type="button" @click="reloadBoard">刷新现场看板</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="arrival-error">{{ errorMessage }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">到场名额</span>
        <strong class="stat-value">{{ board?.summary.到场名额 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">有效凭据</span>
        <strong class="stat-value">{{ board?.summary.有效凭据 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待确认凭据</span>
        <strong class="stat-value">{{ board?.summary.待确认凭据 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">无效凭据</span>
        <strong class="stat-value text-danger">{{ board?.summary.无效凭据 ?? 0 }}</strong>
      </article>
    </div>

    <!-- 导入区 -->
    <section class="arrival-panel">
      <h3>导入到场安排</h3>
      <form class="arrival-form" @submit.prevent="submitImport">
        <label class="arrival-field">
          <span>来源文件</span>
          <input v-model="sourceName" data-testid="arrival-source" placeholder="到场安排.xlsx" />
        </label>
        <label class="arrival-field">
          <span>值班员</span>
          <input v-model="operator" data-testid="arrival-operator" placeholder="王运营" />
        </label>
        <label class="arrival-field">
          <span>上传 CSV</span>
          <input type="file" accept=".csv,text/csv" data-testid="arrival-file" @change="onFile" />
        </label>
      </form>

      <p class="hint">
        字段：运输单号、布展场次、预计到场时间、卸货时段（可选，用于歧义时现场指定唯一时段）、
        车牌号（可选）、负责人（可选）。也可直接从表格粘贴，第一行可以是表头。
      </p>
      <textarea
        v-model="pasted"
        class="arrival-textarea"
        data-testid="arrival-paste"
        rows="5"
        placeholder="运输单号,布展场次,预计到场时间,卸货时段,车牌号&#10;TRAN-0001,2026秋季科技文化博览会-日场,2026-09-15 11:00,,沪A·12345"
      ></textarea>
      <div class="page-actions">
        <button class="btn primary" data-testid="arrival-submit" type="button" :disabled="submitting" @click="submitImport">
          {{ submitting ? '导入中…' : '开始导入' }}
        </button>
        <button class="btn ghost" data-testid="arrival-sample" type="button" @click="fillSample">填入甲/乙示例</button>
        <button class="btn ghost" data-testid="arrival-workbench" type="button" @click="router.push('/arrival')">
          到场安排在册明细
        </button>
      </div>
    </section>

    <!-- 导入批次 -->
    <section class="arrival-panel">
      <h3>导入批次</h3>
      <table class="data-table" v-if="batches.length">
        <thead>
          <tr><th>批次</th><th>来源文件</th><th>值班员</th><th>导入时间</th><th>行数</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="batch in batches" :key="batch.batch_id" :data-testid="`batch-${batch.batch_id}`">
            <td>{{ batch.batch_id }}</td>
            <td>{{ batch.source_name }}</td>
            <td>{{ batch.operator || '—' }}</td>
            <td>{{ batch.imported_at }}</td>
            <td>{{ batch.total_rows }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`open-receipt-${batch.batch_id}`" @click="openReceipt(batch.batch_id)">
                打开回执
              </button>
              <button class="link" type="button" :data-testid="`export-receipt-${batch.batch_id}`" @click="exportReceipt(batch.batch_id)">
                导出调度回执
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty-state">还没有导入记录</p>
    </section>

    <!-- 回执详情 -->
    <section v-if="receipt" class="arrival-panel" data-testid="arrival-receipt">
      <header class="page-head">
        <div>
          <h3>调度回执 #{{ receipt.batch_id }}</h3>
          <p class="page-desc">
            来源 {{ receipt.source_name }} · 值班员 {{ receipt.operator || '—' }} ·
            导入 {{ receipt.imported_at }} · 重新打开 {{ receipt.opened_at }}
          </p>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="receipt-export" @click="exportReceipt(receipt.batch_id)">
            导出调度回执
          </button>
          <button class="btn ghost" type="button" data-testid="receipt-close" @click="receipt = null">关闭</button>
        </div>
      </header>

      <p class="summary-line" data-testid="receipt-summary">
        总 {{ receipt.summary['总行数'] ?? receipt.total_rows }} 行 ·
        新建 {{ receipt.summary['新建'] ?? 0 }} · 更新 {{ receipt.summary['更新'] ?? 0 }} ·
        未变化 {{ receipt.summary['未变化'] ?? 0 }} · 拒绝 {{ receipt.summary['拒绝'] ?? 0 }} ·
        时段歧义 {{ receipt.summary['时段歧义'] ?? 0 }} · 无效凭据 {{ receipt.summary['无效凭据'] ?? 0 }}
      </p>

      <table class="data-table" data-testid="receipt-rows">
        <thead>
          <tr>
            <th>行</th><th>运输单号</th><th>布展场次</th><th>预计到场时间</th>
            <th>处理结果</th><th>名额</th><th>凭据</th><th>凭据状态</th>
            <th>关联时段</th><th>缺失记录</th><th>说明</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in receipt.rows"
            :key="row.row_no"
            :data-testid="`receipt-row-${row.row_no}`"
            :data-result="row.result"
            :class="row.result === 'ok' ? '' : 'row-warn'"
          >
            <td>{{ row.row_no }}</td>
            <td>{{ row.运输单号 || '—' }}</td>
            <td>{{ row.布展场次 || '—' }}</td>
            <td>{{ row.预计到场时间 || '—' }}</td>
            <td>
              <span :class="resultClass(row)">{{ row.result_label }}</span>
            </td>
            <td>{{ row.名额编号 || '—' }}</td>
            <td>{{ row.凭据编号 || '—' }}</td>
            <td>{{ row.凭据状态 || '—' }}</td>
            <td>{{ row.associated_slots.join('、') || '—' }}</td>
            <td class="text-danger">{{ row.missing_records.join('；') || '—' }}</td>
            <td>{{ row.messages.join('；') || '—' }}</td>
          </tr>
        </tbody>
      </table>

      <h4>卸货时段占用（按当前实际数据）</h4>
      <table class="data-table" data-testid="receipt-slots">
        <thead>
          <tr><th>时段</th><th>场次</th><th>时间窗</th><th>容量</th><th>占用车次</th><th>剩余</th><th>车辆</th></tr>
        </thead>
        <tbody>
          <tr v-for="slot in receipt.slot_occupancy" :key="slot.时段编号" :data-testid="`slot-${slot.时段编号}`">
            <td>{{ slot.时段编号 }}</td>
            <td>{{ slot.布展场次 }}</td>
            <td>{{ slot.开始时间 }} ~ {{ slot.结束时间 }}</td>
            <td>{{ slot.容量 }}</td>
            <td :class="{ 'text-danger': slot.超员 }">{{ slot.占用车次 }}</td>
            <td>{{ slot.剩余 }}</td>
            <td>
              <span v-for="vehicle in slot.车辆" :key="vehicle.arrival_id" class="vehicle-chip">
                {{ vehicle.运输单号 }}（{{ vehicle.车牌号 || '无车牌' }}·{{ vehicle.凭据状态 }}）
              </span>
            </td>
          </tr>
        </tbody>
      </table>

      <div class="credential-grid">
        <section>
          <h4 class="text-danger">无效卸货凭据</h4>
          <ul v-if="receipt.invalid_credentials.length" data-testid="invalid-credentials">
            <li v-for="item in receipt.invalid_credentials" :key="item.arrival_id">
              {{ item.名额编号 }} · {{ item.运输单号 }} · {{ item.卸货时段 || '未绑定时段' }} · {{ item.原因 }}
            </li>
          </ul>
          <p v-else class="empty-state">无</p>
        </section>
        <section>
          <h4>待确认卸货凭据</h4>
          <ul v-if="receipt.pending_credentials.length" data-testid="pending-credentials">
            <li v-for="item in receipt.pending_credentials" :key="item.arrival_id">
              {{ item.名额编号 }} · {{ item.运输单号 }} · {{ item.卸货时段 || '未绑定时段' }} · {{ item.原因 }}
            </li>
          </ul>
          <p v-else class="empty-state">无</p>
        </section>
      </div>
    </section>

    <!-- 现场看板 -->
    <section class="arrival-panel" data-testid="arrival-board">
      <h3>现场时段看板</h3>
      <table class="data-table" v-if="board?.slots.length">
        <thead>
          <tr><th>时段</th><th>场次</th><th>时间窗</th><th>容量</th><th>占用车次</th><th>有效</th><th>剩余</th><th>车辆</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="slot in board.slots"
            :key="slot.时段编号"
            :data-testid="`board-slot-${slot.时段编号}`"
            :data-occupied="slot.占用车次"
            :class="{ 'row-warn': slot.超员 }"
          >
            <td>{{ slot.时段编号 }}</td>
            <td>{{ slot.布展场次 }}</td>
            <td>{{ slot.开始时间 }} ~ {{ slot.结束时间 }}</td>
            <td>{{ slot.容量 }}</td>
            <td>{{ slot.占用车次 }}</td>
            <td>{{ slot.有效车次 }}</td>
            <td>{{ slot.剩余 }}</td>
            <td>
              <span v-for="vehicle in slot.车辆" :key="vehicle.arrival_id" class="vehicle-chip">
                {{ vehicle.运输单号 }}（{{ vehicle.车牌号 || '无车牌' }}·{{ vehicle.凭据状态 }}）
              </span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty-state">暂无卸货时段</p>

      <h4>到场名额</h4>
      <table class="data-table" v-if="board?.arrivals.length">
        <thead>
          <tr><th>名额</th><th>运输单号</th><th>场次</th><th>预计到场时间</th><th>时段</th><th>车牌</th><th>凭据</th><th>凭据状态</th><th>状态</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in board.arrivals" :key="row.id" :data-testid="`board-arrival-${row.id}`">
            <td>{{ row.名额编号 }}</td>
            <td>{{ row.运输单号 }}</td>
            <td>{{ row.布展场次 }}</td>
            <td>{{ row.预计到场时间 }}</td>
            <td>{{ row.卸货时段 || '—' }}</td>
            <td>{{ row.车牌号 || '—' }}</td>
            <td>{{ row.凭据编号 }}</td>
            <td :class="row.凭据状态 === '无效' ? 'text-danger' : ''">{{ row.凭据状态 }}</td>
            <td>{{ row.status }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty-state">暂无到场名额</p>

      <div class="credential-grid">
        <section>
          <h4 class="text-danger">现场无效卸货凭据（{{ board?.invalid_credentials.length ?? 0 }}）</h4>
          <ul v-if="board?.invalid_credentials.length" data-testid="board-invalid-credentials">
            <li v-for="item in board.invalid_credentials" :key="item.arrival_id">
              <strong>{{ item.名额编号 }}</strong> · {{ item.运输单号 }} ·
              时段 {{ item.卸货时段 || '未绑定' }} · 凭据 {{ item.凭据编号 }} · {{ item.原因 }}
            </li>
          </ul>
          <p v-else class="empty-state">无</p>
        </section>
        <section>
          <h4 class="text-warn">待确认卸货凭据（{{ board?.pending_credentials.length ?? 0 }}）</h4>
          <ul v-if="board?.pending_credentials.length" data-testid="board-pending-credentials">
            <li v-for="item in board.pending_credentials" :key="item.arrival_id">
              <strong>{{ item.名额编号 }}</strong> · {{ item.运输单号 }} ·
              时段 {{ item.卸货时段 || '未绑定' }} · 凭据 {{ item.凭据编号 }} · {{ item.原因 }}
            </li>
          </ul>
          <p v-else class="empty-state">无</p>
        </section>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  downloadReceipt,
  fetchBoard,
  fetchImports,
  fetchReceipt,
  importArrivalCsv,
  importArrivalRows,
  parseRows,
} from '@/api/arrival-client'
import type { ArrivalBoard, ImportBatch, ImportReceipt, ImportRowResult } from '@/data/arrival-types'

const HEADERS = ['运输单号', '布展场次', '预计到场时间', '卸货时段', '车牌号', '负责人']

const router = useRouter()

const sourceName = ref('到场安排.xlsx')
const operator = ref('王运营')
const pasted = ref('')
const csvText = ref('')
const submitting = ref(false)
const errorMessage = ref('')
const batches = ref<ImportBatch[]>([])
const receipt = ref<ImportReceipt | null>(null)
const board = ref<ArrivalBoard | null>(null)

function resultClass(row: ImportRowResult): string {
  if (row.result === 'ok') return 'text-success'
  if (row.result === 'ambiguous_slot' || row.result === 'duplicate_row') return 'text-warn'
  return 'text-danger'
}

function onFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  sourceName.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    csvText.value = String(reader.result ?? '')
    pasted.value = csvText.value
  }
  reader.readAsText(file, 'utf-8')
}

function fillSample() {
  pasted.value = [
    '运输单号,布展场次,预计到场时间,卸货时段,车牌号',
    'TRAN-0001,2026秋季科技文化博览会-日场,2026-09-15 11:00,,沪A·12345',
    'TRAN-0004,2026秋季科技文化博览会-日场,2026-09-15 09:00,,沪C·24680',
  ].join('\n')
}

async function submitImport() {
  submitting.value = true
  errorMessage.value = ''
  try {
    const rows = parseRows(pasted.value, HEADERS)
    if (!rows.length) throw new Error('请先粘贴或上传至少一行到场安排')
    const result = csvText.value && !pasted.value
      ? await importArrivalCsv(csvText.value, sourceName.value, operator.value)
      : await importArrivalRows(rows, sourceName.value, operator.value)
    receipt.value = result
    await Promise.all([refreshBatches(), reloadBoard()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入失败'
  } finally {
    submitting.value = false
  }
}

async function openReceipt(batchId: number) {
  errorMessage.value = ''
  try {
    receipt.value = await fetchReceipt(batchId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执读取失败'
  }
}

async function exportReceipt(batchId: number) {
  errorMessage.value = ''
  try {
    await downloadReceipt(batchId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执导出失败'
  }
}

async function refreshBatches() {
  batches.value = await fetchImports()
}

async function reloadBoard() {
  board.value = await fetchBoard()
}

onMounted(async () => {
  try {
    await Promise.all([refreshBatches(), reloadBoard()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '数据加载失败'
  }
})
</script>

<style scoped>
.arrival-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 16px;
}
.arrival-panel h3 { margin: 0 0 10px; }
.arrival-panel h4 { margin: 16px 0 8px; }
.arrival-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; }
.arrival-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.arrival-field input { padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.arrival-textarea {
  width: 100%;
  margin: 8px 0;
  box-sizing: border-box;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
  font-family: monospace;
  font-size: 12px;
}
.hint { color: var(--muted); font-size: 12px; margin: 8px 0; }
.summary-line { font-size: 13px; background: #f8f9fa; border-radius: 6px; padding: 8px 12px; }
.row-warn { background: #fff7e6; }
.text-success { color: #52c41a; }
.text-warn { color: #fa8c16; }
.text-danger { color: #f5222d; }
.vehicle-chip {
  display: inline-block;
  margin: 2px 6px 2px 0;
  padding: 2px 8px;
  background: #e8f4ff;
  border-radius: 4px;
  font-size: 12px;
}
.credential-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 12px; }
.credential-grid ul { margin: 0; padding-left: 18px; font-size: 13px; }
</style>
