import { api } from './client'
import type {
  DeleteCheck, Installation, PowerUnit, Rack, RackView, Room, SiteNode,
} from '@/types/racks'

export const racksApi = {
  sites: () => api.get<SiteNode[]>('/racks/sites').then((r) => r.data),

  rooms: (siteId?: number) => api.get<Room[]>('/racks/rooms', { params: siteId ? { site_id: siteId } : undefined }).then((r) => r.data),
  createRoom: (data: { site_id: number; name: string; code?: string; description?: string }) =>
    api.post<Room>('/racks/rooms', data).then((r) => r.data),
  updateRoom: (id: number, data: Record<string, unknown>) => api.put<Room>(`/racks/rooms/${id}`, data).then((r) => r.data),
  deleteRoom: (id: number) => api.delete(`/racks/rooms/${id}`).then((r) => r.data),

  list: (params?: { site_id?: number; room_id?: number }) =>
    api.get<Rack[]>('/racks', { params }).then((r) => r.data),
  create: (data: Record<string, unknown>) => api.post<Rack>('/racks', data).then((r) => r.data),
  get: (id: number) => api.get<RackView>(`/racks/${id}`).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) => api.put<Rack>(`/racks/${id}`, data).then((r) => r.data),
  deleteCheck: (id: number) => api.get<DeleteCheck>(`/racks/${id}/delete-check`).then((r) => r.data),
  remove: (id: number) => api.delete(`/racks/${id}`).then((r) => r.data),

  installations: (rackId: number) => api.get<Installation[]>(`/racks/${rackId}/installations`).then((r) => r.data),
  install: (rackId: number, data: Record<string, unknown>) =>
    api.post<Installation>(`/racks/${rackId}/installations`, data).then((r) => r.data),
  updateInstallation: (rackId: number, instId: number, data: Record<string, unknown>) =>
    api.put<Installation>(`/racks/${rackId}/installations/${instId}`, data).then((r) => r.data),
  uninstall: (rackId: number, instId: number) =>
    api.delete(`/racks/${rackId}/installations/${instId}`).then((r) => r.data),

  powerUnits: (rackId: number) => api.get<PowerUnit[]>(`/racks/${rackId}/power-units`).then((r) => r.data),
  createPowerUnit: (rackId: number, data: Record<string, unknown>) =>
    api.post<PowerUnit>(`/racks/${rackId}/power-units`, data).then((r) => r.data),
  deletePowerUnit: (rackId: number, pduId: number) =>
    api.delete(`/racks/${rackId}/power-units/${pduId}`).then((r) => r.data),
  addPowerConnection: (rackId: number, data: Record<string, unknown>) =>
    api.post(`/racks/${rackId}/power-connections`, data).then((r) => r.data),
  deletePowerConnection: (rackId: number, connId: number) =>
    api.delete(`/racks/${rackId}/power-connections/${connId}`).then((r) => r.data),
}
