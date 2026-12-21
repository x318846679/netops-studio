import { api } from './client'
import type {
  InventoryAiMovementDraft,
  InventoryStockRow,
  InventorySummary,
  Material,
  MaterialCategory,
  MovementFilters,
  StockFilters,
  StockLoan,
  StockMovement,
} from '@/types/inventory'

export const inventoryApi = {
  // ---- 库存总览 ----
  summary: () => api.get<InventorySummary>('/inventory/summary').then((r) => r.data),
  stock: (filters?: StockFilters) =>
    api.get<InventoryStockRow[]>('/inventory/stock', { params: filters }).then((r) => r.data),

  // ---- 物料分类 ----
  categories: () => api.get<MaterialCategory[]>('/inventory/categories').then((r) => r.data),
  createCategory: (data: Record<string, unknown>) =>
    api.post<MaterialCategory>('/inventory/categories', data).then((r) => r.data),
  updateCategory: (id: number, data: Record<string, unknown>) =>
    api.put<MaterialCategory>(`/inventory/categories/${id}`, data).then((r) => r.data),
  removeCategory: (id: number) => api.delete(`/inventory/categories/${id}`).then((r) => r.data),

  // ---- 物料主数据 ----
  materials: (filters?: { keyword?: string; category_id?: number; enabled?: boolean }) =>
    api.get<Material[]>('/inventory/materials', { params: filters }).then((r) => r.data),
  createMaterial: (data: Record<string, unknown>) =>
    api.post<Material>('/inventory/materials', data).then((r) => r.data),
  updateMaterial: (id: number, data: Record<string, unknown>) =>
    api.put<Material>(`/inventory/materials/${id}`, data).then((r) => r.data),
  removeMaterial: (id: number) => api.delete(`/inventory/materials/${id}`).then((r) => r.data),

  // ---- 出入库流水 ----
  movements: (filters?: MovementFilters) =>
    api.get<StockMovement[]>('/inventory/movements', { params: filters }).then((r) => r.data),
  createMovement: (data: Record<string, unknown>) =>
    api.post<StockMovement>('/inventory/movements', data).then((r) => r.data),
  removeMovement: (id: number) => api.delete(`/inventory/movements/${id}`).then((r) => r.data),
  parseMovement: (text: string, direction?: 'in' | 'out') =>
    api.post<InventoryAiMovementDraft>('/inventory/ai/parse-movement', { text, direction }).then((r) => r.data),

  // ---- 借用 ----
  loans: (filters?: { status?: string; borrower?: string; material_id?: number }) =>
    api.get<StockLoan[]>('/inventory/loans', { params: filters }).then((r) => r.data),
  createLoan: (data: Record<string, unknown>) =>
    api.post<StockLoan>('/inventory/loans', data).then((r) => r.data),
  returnLoan: (id: number, data: Record<string, unknown>) =>
    api.post<StockLoan>(`/inventory/loans/${id}/return`, data).then((r) => r.data),
}
