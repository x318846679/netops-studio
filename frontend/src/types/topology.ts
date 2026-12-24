export interface TopologyIntro {
  principle: string
  scenarios: string[]
  key_points: string[]
}

export interface Topology {
  id: number
  name: string
  category: string
  description: string | null
  site_id: number | null
  current_version: number
  /** 乐观锁修订号，每次变更递增 */
  revision: number
  created_at: string
  updated_at: string
  node_count: number
  edge_count: number
  design_intro?: TopologyIntro | null
}

export interface TopoNode {
  id: number
  topology_id: number
  device_id: number | null
  printer_id: number | null
  icon_id: number | null
  name: string
  device_type: string | null
  device_ip: string | null
  site_id: number | null
  status: string | null
  connection_type: string | null
  is_group: boolean
  /** device=真实设备，printer=打印机，point=终端点位（仅展示），group=分组/区域 */
  node_type: 'device' | 'printer' | 'point' | 'group'
  layer: number
  zone: string | null
  pos_x: number
  pos_y: number
  width: number | null
  height: number | null
  notes: string | null
  /** 示意设备应做的网络配置（VLAN/路由/安全策略等），AI 生成演示拓扑时写入 */
  config_note?: string | null
  icon_path: string | null
  device_name: string | null
  printer_name: string | null
  printer_ip: string | null
  link_count: number
  /** 关联设备的接口数量 */
  interface_count: number
  /** 其中运行状态为 up 的接口数 */
  interface_up_count: number
  /** 其中运行状态为 down 的接口数 */
  interface_down_count: number
}

export type TopoEdgeLineStyle = 'straight' | 'orthogonal'

/** 连线角色：auto=按关联链路自动判断，physical=物理链路，logical=逻辑链路，backup=冗余/备份链路 */
export type EdgeLinkRole = 'auto' | 'physical' | 'logical' | 'backup'

export const EDGE_LINK_ROLES: Array<{ value: EdgeLinkRole; label: string }> = [
  { value: 'auto', label: '自动判断' },
  { value: 'physical', label: '物理链路' },
  { value: 'logical', label: '逻辑链路' },
  { value: 'backup', label: '冗余备份' },
]

export interface TopoEdge {
  id: number
  topology_id: number
  source_node_id: number
  target_node_id: number
  link_id: number | null
  is_decorative: boolean
  line_style: TopoEdgeLineStyle
  link_role?: EdgeLinkRole
  notes: string | null
  link_name: string | null
  link_type: string | null
  bandwidth: string | null
  link_status: string | null
  source_port: string | null
  target_port: string | null
  port_label: string | null
}

export interface TopologyVersion {
  id: number
  topology_id: number
  version: number
  description: string | null
  created_at: string
  created_by: number | null
}

export interface TopologySnapshot {
  name: string
  category: string
  description: string | null
  site_id: number | null
  design_intro?: TopologyIntro | null
  nodes: Array<Record<string, unknown> & { id: number }>
  edges: Array<Record<string, unknown> & { id: number }>
}

export const TOPOLOGY_CATEGORIES: Record<string, string> = {
  enterprise: '企业整体网络拓扑',
  wan: 'WAN 网络拓扑',
  lan: 'LAN 网络拓扑',
  vpn: 'VPN 网络拓扑',
  physical: '物理网络拓扑',
  l3: '三层逻辑网络拓扑',
  branch: '分支机构网络拓扑',
}

/** 拓扑分析置信度 */
export type AnalysisConfidence = 'high' | 'medium' | 'low'

export const CONFIDENCE_META: Record<AnalysisConfidence, { label: string; color: string }> = {
  high: { label: '高置信度', color: 'green' },
  medium: { label: '中置信度', color: 'blue' },
  low: { label: '低置信度', color: 'orange' },
}

/** 分析出的单台设备事实 */
export interface AnalysisDevice {
  device_id: number
  device_name: string
  management_ip: string | null
  backup_id: number | null
  backup_version: number | null
  interface_count: number
  ip_interface_count: number
  static_route_count: number
  address_set_count: number
  vrf_count: number
  interfaces: Array<{
    name: string
    ip_address: string | null
    description: string | null
    zone: string | null
  }>
  static_routes: Array<{ destination: string; next_hop: string; interface: string }>
  address_sets: Record<string, string[]>
}

/** 待确认的线路关系 */
export interface AnalysisLink {
  source_device_id: number
  source_device_name: string
  source_interface: string | null
  target_device_id: number | null
  target_device_name: string | null
  target_interface: string | null
  evidence: string
  confidence: AnalysisConfidence
  link_type: string
  bandwidth: string | null
  already_exists: boolean
}

/** 待确认的 IP 网段划分 */
export interface AnalysisPrefix {
  cidr: string
  source: string
  evidence: string
  confidence: AnalysisConfidence
  gateway: string | null
  site_id: number | null
  device_id: number | null
  interface_name: string | null
  address_set: string | null
  already_exists: boolean
}

/** 自动分析可选设备 */
export interface AnalysisDeviceOption {
  device_id: number
  device_name: string
  management_ip: string | null
  has_backup: boolean
  has_discovery: boolean
  backup_version: number | null
}

/** 拓扑自动分析结果（草稿） */
export interface TopologyAnalysis {
  device_ids: number[]
  analyzed_devices: AnalysisDevice[]
  links: AnalysisLink[]
  prefixes: AnalysisPrefix[]
  summary: {
    device_count: number
    link_count: number
    high_confidence_links: number
    prefix_count: number
    new_prefix_count: number
  }
  /** AI 辅助解读（可选，失败时为空） */
  ai_comment: string | null
}

/** 分析草稿落库结果 */
export interface AnalysisApplyResult {
  created_nodes: number
  created_links: number
  created_edges: number
  created_prefixes: number
  created_addresses: number
  skipped: string[]
  message: string
}

/** 网段来源中文名 */
export const PREFIX_SOURCE_LABELS: Record<string, string> = {
  interface: '接口地址',
  address_set: '地址集合',
  route: '静态路由',
  network_scan: '扫描网段',
}

/** AI 生成的演示拓扑节点（均为示意设备，不关联真实资产） */
export interface GeneratedTopoNode {
  key: string
  name: string
  device_type: string | null
  device_ip: string | null
  layer: number
  zone: string | null
  pos_x: number
  pos_y: number
  status: string | null
  config_note?: string | null
}

export interface GeneratedTopoEdge {
  source: string
  target: string
  label: string | null
  line_style: TopoEdgeLineStyle
  link_role?: EdgeLinkRole
}

export interface TopologyGenerateResult {
  /** ai=大模型生成，rule=未启用/失败时按内置规则生成 */
  source: 'ai' | 'rule'
  model: string | null
  summary: string
  nodes: GeneratedTopoNode[]
  edges: GeneratedTopoEdge[]
  intro: TopologyIntro | null
  applied: boolean
  created_nodes: number
  created_edges: number
  revision?: number | null
  auto_snapshot_version?: number | null
  fallback_reason?: string | null
}

export interface TopologyGeneratePayload {
  description: string
  apply?: boolean
  replace?: boolean
  expected_revision?: number
}

export interface DraftValidation {
  valid: boolean
  errors: string[]
  warnings: string[]
}

export interface DraftDiff {
  replace: boolean
  added_nodes: string[]
  removed_nodes: string[]
  modified_nodes: string[]
  added_edges: number
  removed_edges: number
  intro_changed: boolean
}

export interface TopologyDraftIn {
  description: string
  replace?: boolean
  expected_revision?: number
}

export interface TopologyDraft {
  id: number
  topology_id: number
  source: 'ai' | 'rule' | 'analysis'
  description: string | null
  status: 'pending' | 'applied' | 'discarded'
  base_revision: number
  replace: boolean
  /** replace=整体重画草稿；patch=增量补丁草稿（对话式改进） */
  mode?: 'replace' | 'patch'
  created_at: string
  applied_at: string | null
  summary: string
  model: string | null
  fallback_reason?: string | null
  nodes: GeneratedTopoNode[]
  edges: GeneratedTopoEdge[]
  intro: TopologyIntro | null
  /** 补丁草稿的操作摘要 */
  operation_summaries?: string[]
  validation: DraftValidation
  diff: DraftDiff
}

/** AI 助手会话 */
export interface TopologyAiSession {
  id: number
  topology_id: number
  title: string
  base_revision: number
  created_at: string
  updated_at: string
}

/** AI 助手消息（payload 含分析结论、补丁与校验结果） */
export interface TopologyAiMessage {
  id: number
  session_id: number
  role: 'user' | 'assistant' | 'system'
  content: string
  payload: {
    analysis?: string
    /** patch=增量补丁；replace=整体重绘 */
    mode?: 'patch' | 'replace'
    operations?: Array<Record<string, unknown>>
    operation_summaries?: string[]
    dropped?: string[]
    errors?: string[]
    warnings?: string[]
    draft_id?: number | null
    source?: 'ai' | 'rule'
    model?: string | null
    fallback_reason?: string | null
    stale_base?: boolean
  }
  base_revision: number
  created_at: string
}

/** 对话请求 */
export interface TopologyAiChatPayload {
  message: string
  session_id?: number
  expected_revision?: number
}

/** 对话响应 */
export interface TopologyAiChatResult {
  session_id: number
  session_title: string
  messages: TopologyAiMessage[]
  analysis: string
  mode?: 'patch' | 'replace'
  operations: Array<Record<string, unknown>>
  operation_summaries: string[]
  dropped: string[]
  errors: string[]
  warnings: string[]
  draft_id: number | null
  source: 'ai' | 'rule'
  model: string | null
  fallback_reason: string | null
  stale_base?: boolean
  message_id: number | null
  revision: number
}

export interface DraftApplyResult {
  draft_id: number
  created_nodes: number
  created_edges: number
  revision: number
  auto_snapshot_version: number | null
  message: string
}
