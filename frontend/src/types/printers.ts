export interface Printer {
  id: number
  code: string
  name: string
  brand: string | null
  model: string | null
  ip: string
  mac: string | null
  site_id: number | null
  location: string | null
  admin_url: string | null
  /** 是否已配置 PJL 作业密码（仅标志，密码明文/密文不回传） */
  has_pjl_password: boolean
  snmp_community: string
  snmp_timeout: number
  print_port: number
  oid_overrides: Record<string, string>
  status: string
  toner_percent: number | null
  drum_percent: number | null
  total_pages: number
  last_error: string | null
  last_seen_at: string | null
  driver_id: number | null
  notes: string | null
  enabled: boolean
  created_at: string
  updated_at: string
}

export interface PrinterJob {
  job_id: number | null
  name: string
  state: string
  state_code: number | null
  reasons: string | null
  pages: number | null
  size_kb: number | null
  user: string | null
  created_at: string | null
}

export interface PrinterState {
  printer_name: string
  printer_state: number | null
  printer_state_text: string | null
  queued_count: number | null
  accepting_jobs: boolean | null
  warnings: string
}

export interface PrinterQueue {
  printer_id: number
  supported: boolean
  message: string
  endpoint: string | null
  jobs: PrinterJob[]
  printer: PrinterState
  queried_at: string
}

export interface PrinterDashboard {
  total: number
  online: number
  offline: number
  error: number
  low_toner: number
  open_alerts: number
  items: Printer[]
}

export interface PrinterDiagnosisItem {
  label: string
  value: string
  ok: boolean | null
}

export interface PrinterDiagnosisSection {
  key: string
  title: string
  items: PrinterDiagnosisItem[]
}

export interface PrinterDiagnosisFinding {
  severity: string
  title: string
  cause: string
  evidence: string
  suggestion: string
}

export interface PrinterDiagnosis {
  printer_id: number
  printer_name: string
  generated_at: string
  sections: PrinterDiagnosisSection[]
  findings: PrinterDiagnosisFinding[]
  summary: string
}

export interface PrinterAiFinding {
  title: string
  detail: string
  severity: string
}

export interface PrinterOidSuggestion {
  key: string
  oid: string
  reason: string
  confidence: 'high' | 'medium' | 'low' | string
  verified: boolean
  value: string | null
}

export interface PrinterOidProbe {
  oid: string
  value: string | null
  ok: boolean
  probed_at: string
}

export interface PrinterAiDiagnosis {
  printer_id: number
  printer_name: string
  generated_at: string
  source: 'ai' | 'rule' | string
  brand_guess: string
  compatibility_score: number
  summary: string
  findings: PrinterAiFinding[]
  oid_suggestions: PrinterOidSuggestion[]
  next_steps: string[]
  probe: { generated_at: string; probes: Array<Record<string, unknown>> }
}

export interface PrinterDailyTrend {
  date: string
  faults: number
  downtime_minutes: number
  events: number
}

export interface PrinterReliabilityStats {
  window_days: number
  window_start: string
  window_end: string
  fault_count: number
  mttr_minutes: number | null
  downtime_minutes: number
  availability_percent: number | null
  fault_rate_per_day: number
  observed_minutes: number
  trend: PrinterDailyTrend[]
}

export interface PrinterStatusEvent {
  id: number
  printer_id: number
  status: string
  status_label: string
  reason: string | null
  total_pages: number
  source: string
  occurred_at: string
}

export interface PrinterFaultEpisode {
  started_at: string
  ended_at: string | null
  duration_minutes: number | null
  status: string
  status_label: string
  reason: string | null
  ongoing: boolean
}

export interface PrinterTimeline {
  printer_id: number
  printer_name: string
  events: PrinterStatusEvent[]
  episodes: PrinterFaultEpisode[]
  stats: PrinterReliabilityStats
}

export interface PrinterReliabilityItem {
  printer_id: number
  printer_name: string
  ip: string
  status: string
  stats: PrinterReliabilityStats
}

export interface PrinterReliabilitySummary {
  printer_count: number
  fault_count: number
  downtime_minutes: number
  mttr_minutes: number | null
  availability_percent: number | null
}

export interface PrinterReliabilityOverview {
  days: number
  items: PrinterReliabilityItem[]
  summary: PrinterReliabilitySummary
  trend: PrinterDailyTrend[]
}

export interface PrinterInspection {
  id: number
  trigger: string
  total: number
  online: number
  printing: number
  error: number
  offline: number
  unknown: number
  low_toner: number
  fault_count: number
  open_alerts: number
  started_at: string
  finished_at: string
  summary: string | null
  details: Array<Record<string, unknown>>
}

export interface PrinterAlert {
  id: number
  printer_id: number
  alert_key: string
  level: string
  message: string
  count: number
  confirmations: number
  pending_since: string | null
  first_at: string | null
  last_at: string | null
  pushed_at: string | null
  resolved_at: string | null
  printer_name: string | null
}

export interface PrinterAlertSetting {
  id: number
  enabled: boolean
  webhook_type: 'wecom' | 'dingtalk'
  webhook_url: string | null
  dedup_minutes: number
  timeout_seconds: number
  require_confirmations: number
}

export interface Consumable {
  id: number
  printer_id: number
  name: string
  kind: string
  model_no: string | null
  capacity_pages: number | null
  life_percent: number | null
  notes: string | null
}

export interface ConsumableChange {
  id: number
  printer_id: number
  consumable_id: number | null
  consumable_name: string
  pages_at_change: number
  quantity: number
  unit_cost: number
  changed_at: string | null
  operator: string | null
  notes: string | null
  created_at: string
}

export interface PrinterCost {
  printer_id: number
  printer_name: string
  total_pages: number
  consumable_cost: number
  cost_per_page: number | null
  change_count: number
  changes: ConsumableChange[]
}

export interface PrinterDriver {
  id: number
  name: string
  brand: string
  model: string | null
  os_type: string
  version: string | null
  file_name: string
  file_size: number
  notes: string | null
}

export interface TestPrintRecord {
  id: number
  printer_id: number
  status: string
  message: string | null
  pages_before: number
  pages_after: number | null
  status_after: string | null
  started_at: string | null
  finished_at: string | null
}

export interface PublicPrinter {
  id: number
  name: string
  code: string
  brand: string | null
  model: string | null
  location: string | null
  ip: string
  status: string
  driver: { id: number; name: string; file_name: string } | null
}

export const PRINTER_STATUS_LABELS: Record<string, string> = {
  online: '在线', printing: '打印中', error: '故障', offline: '离线',
  unknown: '未知', maintenance: '维护',
}
