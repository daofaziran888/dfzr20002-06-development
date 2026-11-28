/** 展品到场安排导入与调度回执类型。 */

export type ImportRowResult = {
  row_no: number
  运输单号: string
  布展场次: string
  预计到场时间: string
  车牌号: string
  负责人: string
  result: string
  result_label: string
  action: 'created' | 'updated' | 'unchanged' | 'rejected'
  transport_id: number | null
  transport_status: string
  schedule_id: number | null
  schedule_status: string
  arrival_id: number | null
  名额编号: string
  凭据编号: string
  凭据状态: string
  status: string
  slot_codes: string[]
  candidate_slot_codes: string[]
  associated_slots: string[]
  missing_records: string[]
  messages: string[]
  slots: SlotOccupancy[]
  candidate_slots: SlotOccupancy[]
}

export type SlotVehicle = {
  arrival_id: number
  运输单号: string
  车牌号: string
  名额编号: string
  凭据编号: string
  凭据状态: string
  status: string
}

export type SlotOccupancy = {
  时段编号: string
  布展场次: string
  schedule_id: number
  开始时间: string
  结束时间: string
  容量: number
  占用车次: number
  有效车次: number
  待确认车次: number
  剩余: number
  超员: boolean
  车辆: SlotVehicle[]
}

export type Credential = {
  arrival_id: number
  名额编号: string
  运输单号: string
  布展场次: string
  卸货时段: string
  凭据编号: string
  凭据状态: string
  status: string
  原因: string
}

export type ImportReceipt = {
  batch_id: number
  source_name: string
  operator: string
  imported_at: string
  opened_at: string
  total_rows: number
  summary: Record<string, number>
  rows: ImportRowResult[]
  slot_occupancy: SlotOccupancy[]
  invalid_credentials: Credential[]
  pending_credentials: Credential[]
}

export type ImportBatch = {
  batch_id: number
  source_name: string
  operator: string
  imported_at: string
  total_rows: number
  summary: Record<string, number>
}

export type ArrivalSession = {
  schedule_id: number
  布展场次: string
  活动名称: string
  布展起始: string
  撤展截止: string
  status: string
  slot_count: number
}

export type ArrivalRecord = {
  id: number
  status: string
  运输单号: string
  布展场次: string
  预计到场时间: string
  卸货时段: string
  名额编号: string
  车牌号: string
  凭据编号: string
  凭据状态: string
}

export type ArrivalBoard = {
  sessions: ArrivalSession[]
  slots: SlotOccupancy[]
  arrivals: ArrivalRecord[]
  invalid_credentials: Credential[]
  pending_credentials: Credential[]
  summary: {
    到场名额: number
    有效凭据: number
    无效凭据: number
    待确认凭据: number
    已卸货: number
  }
}
