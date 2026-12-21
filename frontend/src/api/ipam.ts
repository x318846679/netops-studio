import { api } from './client'
import type {
  AddressImportPreview, AddressImportResult, AddressList, AllocationHints,
  ArpProbeApplyResult, ArpProbeConfig, ArpProbeRecordPage,
  ArpProbeRunResult, ArpProbeScope, ConflictReport, IpAddress, IpamStats, Prefix, PrefixDetail,
  Vlan, Vrf,
} from '@/types/ipam'

/** 单设备 ARP 探测：后端连接/命令/重试最坏约 3 分钟，留足余量避免前端先超时。 */
const ARP_PROBE_TIMEOUT = 180_000
/** 全量探测逐台串行，耗时随设备数增长，单独放宽到 10 分钟。 */
const ARP_ALL_PROBE_TIMEOUT = 600_000

export const ipamApi = {
  vrfs: () => api.get<Vrf[]>('/ipam/vrfs').then((r) => r.data),
  createVrf: (data: { name: string; rd?: string; site_id?: number; description?: string }) =>
    api.post<Vrf>('/ipam/vrfs', data).then((r) => r.data),
  deleteVrf: (id: number) => api.delete(`/ipam/vrfs/${id}`).then((r) => r.data),

  vlans: () => api.get<Vlan[]>('/ipam/vlans').then((r) => r.data),
  createVlan: (data: { vlan_id: number; name: string; site_id?: number; description?: string }) =>
    api.post<Vlan>('/ipam/vlans', data).then((r) => r.data),
  deleteVlan: (id: number) => api.delete(`/ipam/vlans/${id}`).then((r) => r.data),

  prefixes: (params?: { site_id?: number; vrf_id?: number }) =>
    api.get<Prefix[]>('/ipam/prefixes', { params }).then((r) => r.data),
  createPrefix: (data: Record<string, unknown>) => api.post<Prefix>('/ipam/prefixes', data).then((r) => r.data),
  prefixDetail: (id: number) => api.get<PrefixDetail>(`/ipam/prefixes/${id}`).then((r) => r.data),
  updatePrefix: (id: number, data: Record<string, unknown>) => api.put<Prefix>(`/ipam/prefixes/${id}`, data).then((r) => r.data),
  deletePrefix: (id: number) => api.delete(`/ipam/prefixes/${id}`).then((r) => r.data),
  checkOverlap: (cidr: string, excludePrefixId?: number) =>
    api.post<{ overlaps: boolean; conflicting_prefixes: Prefix[] }>('/ipam/prefixes/check-overlap', {
      cidr, exclude_prefix_id: excludePrefixId,
    }).then((r) => r.data),

  addresses: (params: { page?: number; page_size?: number; prefix_id?: number; status?: string; keyword?: string }) =>
    api.get<AddressList>('/ipam/addresses', { params }).then((r) => r.data),
  addressesExportUrl: '/ipam/addresses/export',
  addressImportTemplateUrl: '/ipam/addresses/import/template',
  createAddress: (data: Record<string, unknown>) => api.post<IpAddress>('/ipam/addresses', data).then((r) => r.data),
  autoAllocate: (data: { prefix_id: number; count: number; status?: string; device_id?: number; purpose?: string; skip_occupied?: boolean }) =>
    api.post<{ allocated: number; addresses: IpAddress[] }>('/ipam/addresses/auto-allocate', data).then((r) => r.data),
  updateAddress: (id: number, data: Record<string, unknown>) => api.put<IpAddress>(`/ipam/addresses/${id}`, data).then((r) => r.data),
  previewAddressImport: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post<AddressImportPreview>('/ipam/addresses/import/preview', form).then((r) => r.data)
  },
  importAddresses: (file: File, options: { update_existing: boolean }) => {
    const form = new FormData()
    form.append('file', file)
    form.append('update_existing', String(options.update_existing))
    return api.post<AddressImportResult>('/ipam/addresses/import', form).then((r) => r.data)
  },
  releaseAddress: (id: number) => api.post<IpAddress>(`/ipam/addresses/${id}/release`).then((r) => r.data),
  deleteAddress: (id: number) => api.delete(`/ipam/addresses/${id}`).then((r) => r.data),

  conflicts: () => api.get<ConflictReport>('/ipam/conflicts').then((r) => r.data),
  stats: () => api.get<IpamStats>('/ipam/stats').then((r) => r.data),

  arpProbes: () => api.get<ArpProbeConfig[]>('/ipam/arp-probes').then((r) => r.data),
  createArpProbe: (data: {
    name: string; scope?: ArpProbeScope; device_id?: number | null; credential_id?: number | null
    command?: string | null; interval_minutes?: number; enabled?: boolean; site_ids?: number[]
  }) => api.post<ArpProbeConfig>('/ipam/arp-probes', data).then((r) => r.data),
  updateArpProbe: (id: number, data: Partial<{
    name: string; scope: ArpProbeScope; device_id: number | null; credential_id: number | null
    command: string | null; interval_minutes: number; enabled: boolean; site_ids: number[]
  }>) => api.put<ArpProbeConfig>(`/ipam/arp-probes/${id}`, data).then((r) => r.data),
  deleteArpProbe: (id: number) => api.delete(`/ipam/arp-probes/${id}`).then((r) => r.data),
  runArpProbe: (id: number, scope: ArpProbeScope = 'device') =>
    api.post<ArpProbeRunResult>(
      `/ipam/arp-probes/${id}/run`,
      undefined,
      { timeout: scope === 'all' ? ARP_ALL_PROBE_TIMEOUT : ARP_PROBE_TIMEOUT },
    ).then((r) => r.data),
  applyArpProbe: (id: number) =>
    api.post<ArpProbeApplyResult>(`/ipam/arp-probes/${id}/apply`).then((r) => r.data),
  arpProbeRecords: (id: number, params?: { page?: number; page_size?: number; keyword?: string }) =>
    api.get<ArpProbeRecordPage>(`/ipam/arp-probes/${id}/records`, { params }).then((r) => r.data),
  clearArpProbeRecords: (id: number) =>
    api.delete<{ removed: number }>(`/ipam/arp-probes/${id}/records`).then((r) => r.data),
  allocationHints: (prefixId?: number) =>
    api.get<AllocationHints>('/ipam/allocation-hints', { params: prefixId ? { prefix_id: prefixId } : undefined }).then((r) => r.data),
  arpSchedulerStatus: () =>
    api.get<{ running: boolean; check_interval_seconds: number }>('/ipam/arp-probe-scheduler').then((r) => r.data),
}
