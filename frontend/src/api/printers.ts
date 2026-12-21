import { api } from './client'
import type {
  Consumable, ConsumableChange, Printer, PrinterAiDiagnosis, PrinterAlert,
  PrinterAlertSetting, PrinterCost, PrinterDashboard, PrinterDiagnosis,
  PrinterDriver, PrinterInspection, PrinterOidProbe, PrinterQueue, PrinterReliabilityOverview,
  PrinterTimeline, PublicPrinter, TestPrintRecord,
} from '@/types/printers'

export const printersApi = {
  list: (params?: { keyword?: string; status?: string; brand?: string }) =>
    api.get<Printer[]>('/printers', { params }).then((r) => r.data),
  get: (id: number) => api.get<Printer>(`/printers/${id}`).then((r) => r.data),
  create: (data: Record<string, unknown>) =>
    api.post<Printer>('/printers', data).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) =>
    api.put<Printer>(`/printers/${id}`, data).then((r) => r.data),
  remove: (id: number) => api.delete(`/printers/${id}`).then((r) => r.data),
  dashboard: () => api.get<PrinterDashboard>('/printers/dashboard').then((r) => r.data),
  refresh: (id: number) => api.post(`/printers/${id}/refresh`).then((r) => r.data),
  diagnose: (id: number) =>
    api.post<PrinterDiagnosis>(`/printers/${id}/diagnose`).then((r) => r.data),
  aiDiagnose: (id: number) =>
    api.post<PrinterAiDiagnosis>(`/printers/${id}/ai-diagnose`, undefined, { timeout: 180000 })
      .then((r) => r.data),
  probeOid: (id: number, oid: string) =>
    api.post<PrinterOidProbe>(`/printers/${id}/probe-oid`, { oid }).then((r) => r.data),
  applyOid: (id: number, key: string, oid: string) =>
    api.post<Printer>(`/printers/${id}/apply-oid`, { key, oid }).then((r) => r.data),
  timeline: (id: number, days = 30) =>
    api.get<PrinterTimeline>(`/printers/${id}/timeline`, { params: { days } }).then((r) => r.data),
  reliability: (days = 30) =>
    api.get<PrinterReliabilityOverview>('/printers/reliability', { params: { days } }).then((r) => r.data),
  inspections: () => api.get<PrinterInspection[]>('/printers/inspections').then((r) => r.data),
  runInspection: () =>
    api.post<PrinterInspection>('/printers/inspections/run').then((r) => r.data),
  refreshAll: () => api.post<{ refreshed: number }>('/printers/refresh-all').then((r) => r.data),
  scheduler: () => api.get<{ running: boolean; check_interval_seconds: number }>('/printers/scheduler').then((r) => r.data),

  alerts: () => api.get<{ open_alerts: number; items: PrinterAlert[] }>('/printers/alerts').then((r) => r.data),
  resolveAlert: (id: number) => api.post(`/printers/alerts/${id}/resolve`).then((r) => r.data),
  alertSetting: () => api.get<PrinterAlertSetting>('/printers/settings').then((r) => r.data),
  saveAlertSetting: (data: Record<string, unknown>) =>
    api.put<PrinterAlertSetting>('/printers/settings', data).then((r) => r.data),

  consumables: (printerId: number) =>
    api.get<Consumable[]>(`/printers/${printerId}/consumables`).then((r) => r.data),
  addConsumable: (printerId: number, data: Record<string, unknown>) =>
    api.post<Consumable>(`/printers/${printerId}/consumables`, data).then((r) => r.data),
  removeConsumable: (printerId: number, id: number) =>
    api.delete(`/printers/${printerId}/consumables/${id}`).then((r) => r.data),
  addConsumableChange: (printerId: number, data: Record<string, unknown>) =>
    api.post<ConsumableChange>(`/printers/${printerId}/consumables/changes`, data).then((r) => r.data),
  cost: (printerId: number) => api.get<PrinterCost>(`/printers/${printerId}/cost`).then((r) => r.data),

  drivers: () => api.get<PrinterDriver[]>('/printers/drivers').then((r) => r.data),
  uploadDriver: (form: FormData) =>
    api.post<PrinterDriver>('/printers/drivers/upload', form).then((r) => r.data),
  removeDriver: (id: number) => api.delete(`/printers/drivers/${id}`).then((r) => r.data),
  bindDriver: (printerId: number, driverId: number | null) =>
    api.post<Printer>(`/printers/${printerId}/bind-driver`, { driver_id: driverId }).then((r) => r.data),

  queue: (printerId: number) =>
    api.get<PrinterQueue>(`/printers/${printerId}/queue`).then((r) => r.data),
  clearJobs: (printerId: number) =>
    api.post<{ ok: boolean; message: string; detail?: string }>(`/printers/${printerId}/clear-jobs`).then((r) => r.data),
  testPrint: (printerId: number) =>
    api.post<TestPrintRecord>(`/printers/${printerId}/test-print`).then((r) => r.data),
  testPrints: (printerId?: number) =>
    api.get<TestPrintRecord[]>('/printers/test-prints', { params: printerId ? { printer_id: printerId } : undefined }).then((r) => r.data),
  configPackageUrl: (printerId: number) => `/api/v1/printers/${printerId}/config-package`,
  qrcodeUrl: (printerId: number) => `/api/v1/printers/${printerId}/qrcode`,
  driverDownloadUrl: (driverId: number) => `/api/v1/printers/drivers/${driverId}/download`,

  publicPrinter: (id: number) => api.get<PublicPrinter>(`/public/printers/${id}`).then((r) => r.data),
}
