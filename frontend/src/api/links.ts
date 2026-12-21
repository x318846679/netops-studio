import { api } from './client'
import type { DeleteCheck, Link, LinkEndpoint, LinkFault, LinkList } from '@/types/links'

export const linksApi = {
  list: (params: { page?: number; page_size?: number; keyword?: string; link_type?: string; status?: string }) =>
    api.get<LinkList>('/links', { params }).then((r) => r.data),
  get: (id: number) => api.get<Link>(`/links/${id}`).then((r) => r.data),
  create: (data: Record<string, unknown>) => api.post<Link>('/links', data).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) => api.put<Link>(`/links/${id}`, data).then((r) => r.data),
  deleteCheck: (id: number) => api.get<DeleteCheck>(`/links/${id}/delete-check`).then((r) => r.data),
  remove: (id: number) => api.delete(`/links/${id}`).then((r) => r.data),

  addEndpoint: (linkId: number, data: Record<string, unknown>) =>
    api.post<LinkEndpoint>(`/links/${linkId}/endpoints`, data).then((r) => r.data),
  updateEndpoint: (linkId: number, endpointId: number, data: Record<string, unknown>) =>
    api.put<LinkEndpoint>(`/links/${linkId}/endpoints/${endpointId}`, data).then((r) => r.data),
  deleteEndpoint: (linkId: number, endpointId: number) =>
    api.delete(`/links/${linkId}/endpoints/${endpointId}`).then((r) => r.data),

  faults: (linkId: number) => api.get<LinkFault[]>(`/links/${linkId}/faults`).then((r) => r.data),
  addFault: (linkId: number, data: Record<string, unknown>) =>
    api.post<LinkFault>(`/links/${linkId}/faults`, data).then((r) => r.data),
  resolveFault: (linkId: number, faultId: number, data: Record<string, unknown>) =>
    api.post<LinkFault>(`/links/${linkId}/faults/${faultId}/resolve`, data).then((r) => r.data),
}
