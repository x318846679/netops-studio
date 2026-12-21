/** IT 物资出入库管理类型定义（内部 IT 自用轻量版）。 */

/** 可登记的出入库类型（借用相关由借用流程自动产生） */
export type MovementType = 'purchase_in' | 'return_in' | 'issue_out' | 'scrap_out'

/** 借用流程自动产生的流水类型 */
export type LoanMovementType = 'loan_out' | 'loan_return'

/** 流水方向 */
export type MovementDirection = 'in' | 'out'

/** 借用单状态 */
export type LoanStatus = 'active' | 'returned' | 'overdue' | 'lost'

/** 库存健康状态 */
export type StockStatus = 'normal' | 'low' | 'below_min' | 'over'

export interface MaterialCategory {
  id: number
  code: string
  name: string
  parent_id: number | null
  sort_order: number
  enabled: boolean
  notes: string | null
  material_count: number
  created_at: string | null
}

export interface Material {
  id: number
  code: string
  name: string
  category_id: number | null
  category_name: string | null
  spec: string | null
  unit: string
  vendor: string | null
  model_name: string | null
  safety_stock: number
  max_stock: number
  min_stock: number
  unit_price: number
  currency: string
  enabled: boolean
  notes: string | null
  created_at: string | null
}

export interface StockMovement {
  id: number
  doc_no: string
  movement_type: string
  direction: string
  material_id: number
  material_code: string | null
  material_name: string | null
  material_unit: string | null
  quantity: number
  unit_price: number
  amount: number
  handler: string | null
  receiver: string | null
  department: string | null
  occurred_at: string
  remark: string | null
  created_at: string | null
}

export interface StockLoan {
  id: number
  doc_no: string
  material_id: number
  material_code: string | null
  material_name: string | null
  material_unit: string | null
  quantity: number
  borrower: string
  department: string | null
  status: string
  loaned_at: string
  due_at: string | null
  returned_at: string | null
  overdue_days: number
  notes: string | null
  created_at: string | null
}

export interface InventoryStockRow {
  material_id: number
  material_code: string
  material_name: string
  category_name: string | null
  spec: string | null
  unit: string
  quantity: number
  unit_price: number
  total_value: number
  min_stock: number
  safety_stock: number
  max_stock: number
  stock_status: string
  status_label: string
}

export interface InventorySummary {
  material_count: number
  total_quantity: number
  total_value: number
  low_stock_count: number
  over_stock_count: number
  active_loan_count: number
  overdue_loan_count: number
  inbound_count_30d: number
  outbound_count_30d: number
}

/** AI 解析出的出入库草稿，需人工确认后才登记 */
export interface InventoryAiMovementDraft {
  movement_type: MovementType | null
  material_id: number | null
  material_code: string | null
  material_name: string | null
  quantity: number | null
  unit_price: number | null
  handler: string | null
  receiver: string | null
  department: string | null
  remark: string | null
  source: 'ai' | 'rule'
  confidence: number
  explanation: string
}

/** 出入库类型中文标签与配色
 *
 * 注意：只有 `purchase_in` / `return_in` / `issue_out` / `scrap_out` 四种可登记；
 * `loan_out` / `loan_return` 由借用流程自动产生；`adjust` / `transfer_*` 为历史
 * 数据保留的只读标签（盘点与调拨功能已从本模块移除）。
 */
export const MOVEMENT_TYPE_META: Record<string, { label: string; color: string; direction: 'in' | 'out' }> = {
  purchase_in: { label: '采购入库', color: 'green', direction: 'in' },
  return_in: { label: '退料入库', color: 'cyan', direction: 'in' },
  loan_return: { label: '归还入库', color: 'blue', direction: 'in' },
  adjust: { label: '盘点调整', color: 'purple', direction: 'in' },
  transfer_in: { label: '调拨入库', color: 'geekblue', direction: 'in' },
  issue_out: { label: '领用出库', color: 'orange', direction: 'out' },
  loan_out: { label: '借出', color: 'volcano', direction: 'out' },
  scrap_out: { label: '报废出库', color: 'red', direction: 'out' },
  transfer_out: { label: '调拨出库', color: 'gold', direction: 'out' },
}

/** 借用单状态中文标签与配色 */
export const LOAN_STATUS_META: Record<LoanStatus, { label: string; color: string }> = {
  active: { label: '借出中', color: 'processing' },
  returned: { label: '已归还', color: 'success' },
  overdue: { label: '已逾期', color: 'error' },
  lost: { label: '已遗失', color: 'default' },
}

/** 库存健康状态中文标签与配色 */
export const STOCK_STATUS_META: Record<StockStatus, { label: string; color: string }> = {
  normal: { label: '正常', color: 'default' },
  low: { label: '低于安全库存', color: 'warning' },
  below_min: { label: '低于最低库存', color: 'error' },
  over: { label: '超出最大库存', color: 'purple' },
}

/** 可登记的出入库类型选项（借用相关不出现在登记列表） */
export const MOVEMENT_TYPE_OPTIONS = [
  { value: 'purchase_in' as MovementType, label: '采购入库' },
  { value: 'return_in' as MovementType, label: '退料入库' },
  { value: 'issue_out' as MovementType, label: '领用出库' },
  { value: 'scrap_out' as MovementType, label: '报废出库' },
]

export const LOAN_STATUS_OPTIONS = (Object.keys(LOAN_STATUS_META) as LoanStatus[]).map((value) => ({
  value,
  label: LOAN_STATUS_META[value].label,
}))

export const STOCK_STATUS_OPTIONS = (Object.keys(STOCK_STATUS_META) as StockStatus[]).map((value) => ({
  value,
  label: STOCK_STATUS_META[value].label,
}))

/** 库存查询筛选参数 */
export interface StockFilters {
  keyword?: string
  category_id?: number
  stock_status?: string
}

/** 流水查询筛选参数 */
export interface MovementFilters {
  keyword?: string
  material_id?: number
  movement_type?: string
  direction?: string
  start?: string
  end?: string
}
