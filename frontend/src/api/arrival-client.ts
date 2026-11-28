/** 展品到场安排导入、调度回执与现场时段看板 API。 */
import { request } from './client'
import type {
  ArrivalBoard,
  ImportBatch,
  ImportReceipt,
  ImportRowResult,
} from '@/data/arrival-types'

const ARRIVAL_BASE = '/api/arrival'

async function readJson<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    let detail = fallback
    try {
      const body = (await response.json()) as { detail?: string }
      if (body?.detail) detail = body.detail
    } catch {
      /* 保留默认提示 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export async function importArrivalRows(
  rows: Record<string, string>[],
  sourceName = '',
  operator = '',
): Promise<ImportReceipt> {
  const response = await request(`${ARRIVAL_BASE}/import`, {
    method: 'POST',
    body: JSON.stringify({ rows, source_name: sourceName, operator }),
  })
  return readJson<ImportReceipt>(response, '到场安排导入失败')
}

export async function importArrivalCsv(
  csv: string,
  sourceName = '',
  operator = '',
): Promise<ImportReceipt> {
  const response = await request(`${ARRIVAL_BASE}/import`, {
    method: 'POST',
    body: JSON.stringify({ csv, source_name: sourceName, operator }),
  })
  return readJson<ImportReceipt>(response, '到场安排导入失败')
}

export async function fetchImports(): Promise<ImportBatch[]> {
  const response = await request(`${ARRIVAL_BASE}/imports`)
  const payload = await readJson<{ items: ImportBatch[] }>(response, '导入回执列表读取失败')
  return payload.items ?? []
}

export async function fetchReceipt(batchId: number): Promise<ImportReceipt> {
  const response = await request(`${ARRIVAL_BASE}/imports/${batchId}`)
  return readJson<ImportReceipt>(response, '导入回执读取失败')
}

export async function downloadReceipt(batchId: number): Promise<void> {
  const response = await request(`${ARRIVAL_BASE}/imports/${batchId}/export`)
  if (!response.ok) throw new Error('调度回执导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `arrival-receipt-${batchId}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function fetchBoard(): Promise<ArrivalBoard> {
  const response = await request(`${ARRIVAL_BASE}/board`)
  return readJson<ArrivalBoard>(response, '现场调度看板读取失败')
}

/** 把用户粘贴或选择的行解析为字典；支持 CSV 表头或制表符分隔。 */
export function parseRows(text: string, headers: string[]): Record<string, string>[] {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (!lines.length) return []

  const split = (line: string) => line.split(/\t|,|，/).map((cell) => cell.trim())
  const first = split(lines[0])
  const hasHeader = first.some((cell) => headers.includes(cell))
  const columns = hasHeader ? first : headers
  const dataLines = hasHeader ? lines.slice(1) : lines
  return dataLines.map((line) => {
    const cells = split(line)
    const row: Record<string, string> = {}
    columns.forEach((column, index) => {
      row[column] = cells[index] ?? ''
    })
    return row
  })
}

export function summarizeRow(row: ImportRowResult): string {
  if (row.action === 'rejected') return '未登记'
  if (row.action === 'created') return '新建名额'
  if (row.action === 'updated') return '更新名额'
  return '无变化'
}
