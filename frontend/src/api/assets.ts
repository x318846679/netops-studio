import { api } from './client'
import type {
  DeleteCheck, Device, DeviceFormValues, DeviceList, DeviceInterface,
  DeviceModel, Icon, IconCategory, IconDeleteResult, ImportPreview, ImportResult, ImportTemplate, RdpCredentialInfo,
  RdpSessionPayload, RdpSessionResult, Site, SiteDeleteCheck, SiteDetail,
} from '@/types/assets'

export const assetsApi = {
  icons: (category?: string) =>
    api.get<Icon[]>('/assets/icons', { params: category ? { category } : undefined }).then((r) => r.data),

  iconCategories: () => api.get<IconCategory[]>('/assets/icons/categories').then((r) => r.data),

  createIconCategory: (data: { name: string; code?: string }) =>
    api.post<IconCategory>('/assets/icons/categories', data).then((r) => r.data),

  deleteIconCategory: (code: string) =>
    api.delete(`/assets/icons/categories/${encodeURIComponent(code)}`),

  importIcons: () => api.post<{ created: number; updated: number; total: number }>('/assets/icons/import').then((r) => r.data),

  uploadIcon: (file: File, category: string, nameZh?: string) => {
    const form = new FormData()
    form.append('file', file)
    form.append('category', category)
    form.append('name_zh', nameZh ?? '')
    return api.post<Icon>('/assets/icons/upload', form).then((r) => r.data)
  },

  /** 更新图标（转移分类、修改中文名/设备类型/启用状态） */
  updateIcon: (id: number, data: { category?: string; name_zh?: string | null; device_type?: string | null; enabled?: boolean }) =>
    api.put<Icon>(`/assets/icons/${id}`, data).then((r) => r.data),

  /** 批量把图标转移到目标分类 */
  moveIconsCategory: (iconIds: number[], category: string) =>
    api.post<{ updated: number; category: string }>('/assets/icons/move-category', {
      icon_ids: iconIds,
      category,
    }).then((r) => r.data),

  /** 删除单个图标（解除设备/拓扑节点引用） */
  removeIcon: (id: number) =>
    api.delete<IconDeleteResult>(`/assets/icons/${id}`).then((r) => r.data),

  /** 批量删除图标 */
  removeIcons: (iconIds: number[]) =>
    api.post<IconDeleteResult>('/assets/icons/batch-delete', { icon_ids: iconIds }).then((r) => r.data),

  sites: () => api.get<Site[]>('/assets/sites').then((r) => r.data),
  createSite: (data: { name: string; code?: string; description?: string }) =>
    api.post<Site>('/assets/sites', data).then((r) => r.data),
  site: (id: number) => api.get<SiteDetail>(`/assets/sites/${id}`).then((r) => r.data),
  updateSite: (id: number, data: { name?: string; code?: string; description?: string }) =>
    api.put<Site>(`/assets/sites/${id}`, data).then((r) => r.data),
  siteDeleteCheck: (id: number) =>
    api.get<SiteDeleteCheck>(`/assets/sites/${id}/delete-check`).then((r) => r.data),
  deleteSite: (id: number) => api.delete(`/assets/sites/${id}`).then((r) => r.data),

  deviceModels: () => api.get<DeviceModel[]>('/assets/device-models').then((r) => r.data),
  createDeviceModel: (data: { vendor: string; model: string; device_type: string; cli_type?: string }) =>
    api.post<DeviceModel>('/assets/device-models', data).then((r) => r.data),

  devices: (params: { page?: number; page_size?: number; keyword?: string; device_type?: string; status?: string }) =>
    api.get<DeviceList>('/assets/devices', { params }).then((r) => r.data),
  device: (id: number) => api.get<Device>(`/assets/devices/${id}`).then((r) => r.data),
  createDevice: (data: DeviceFormValues) => api.post<Device>('/assets/devices', data).then((r) => r.data),
  updateDevice: (id: number, data: Partial<DeviceFormValues>) =>
    api.put<Device>(`/assets/devices/${id}`, data).then((r) => r.data),
  deleteCheck: (id: number) => api.get<DeleteCheck>(`/assets/devices/${id}/delete-check`).then((r) => r.data),
  deleteDevice: (id: number) => api.delete(`/assets/devices/${id}`).then((r) => r.data),
  /** 在服务端本机拉起 mstsc 远程桌面（服务端与浏览器同机时点一下即弹出窗口） */
  launchRdp: (id: number) =>
    api.post<{ message: string; target: string }>(`/assets/devices/${id}/launch-rdp`).then((r) => r.data),
  /** 查询设备已保存的图形会话账号信息（后端不返回密码明文） */
  rdpCredential: (id: number, protocol: 'rdp' | 'vnc' = 'rdp') =>
    api.get<RdpCredentialInfo>(`/assets/devices/${id}/rdp-credential`, { params: { protocol } }).then((r) => r.data),
  /** 后端生成加密连接票据，浏览器只拿到 token 与网关地址 */
  rdpSession: (id: number, data: RdpSessionPayload) =>
    api.post<RdpSessionResult>(`/assets/devices/${id}/rdp-session`, data).then((r) => r.data),

  // 批量导入
  importSchema: () => api.get<ImportTemplate>('/assets/devices/import/schema').then((r) => r.data),
  importTemplateUrl: '/assets/devices/import/template',
  previewImport: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post<ImportPreview>('/assets/devices/import/preview', form).then((r) => r.data)
  },
  importDevices: (
    file: File,
    options: { update_existing: boolean; create_refs: boolean; import_credentials: boolean },
  ) => {
    const form = new FormData()
    form.append('file', file)
    form.append('update_existing', String(options.update_existing))
    form.append('create_refs', String(options.create_refs))
    form.append('import_credentials', String(options.import_credentials))
    return api.post<ImportResult>('/assets/devices/import', form).then((r) => r.data)
  },

  addInterface: (deviceId: number, data: Partial<DeviceInterface>) =>
    api.post<DeviceInterface>(`/assets/devices/${deviceId}/interfaces`, data).then((r) => r.data),
  updateInterface: (deviceId: number, ifaceId: number, data: Partial<DeviceInterface>) =>
    api.put<DeviceInterface>(`/assets/devices/${deviceId}/interfaces/${ifaceId}`, data).then((r) => r.data),
  deleteInterface: (deviceId: number, ifaceId: number) =>
    api.delete(`/assets/devices/${deviceId}/interfaces/${ifaceId}`).then((r) => r.data),
}
