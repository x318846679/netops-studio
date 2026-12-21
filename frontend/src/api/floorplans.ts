import { api } from './client'
import type { BackgroundInfo, FloorPlan } from '@/types/floorplans'

export const floorplansApi = {
  list: () => api.get<FloorPlan[]>('/floorplans').then((r) => r.data),
  get: (id: number) => api.get<FloorPlan>(`/floorplans/${id}`).then((r) => r.data),
  create: (data: { name: string; description?: string; site_id?: number }) =>
    api.post<FloorPlan>('/floorplans', data).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) =>
    api.put<FloorPlan>(`/floorplans/${id}`, data).then((r) => r.data),
  remove: (id: number) => api.delete(`/floorplans/${id}`).then((r) => r.data),
  saveDrawing: (id: number, data: { elements: unknown[]; width?: number; height?: number }) =>
    api.put<FloorPlan>(`/floorplans/${id}/drawing`, data).then((r) => r.data),
  uploadBackground: (id: number, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post<BackgroundInfo>(`/floorplans/${id}/background`, form).then((r) => r.data)
  },
  removeBackground: (id: number) => api.delete(`/floorplans/${id}/background`).then((r) => r.data),
}
