/**
 * 拓扑专业制图与设计体检的纯逻辑：分层推断、连线语义解析、设计合理性检查。
 * 不依赖 React / Cytoscape，便于单测（node --test）。
 */
import type { TopoEdge, TopoNode } from '../../types/topology'

export type ResolvedEdgeRole = 'physical' | 'logical' | 'backup'
export type EdgeStatusTone = 'up' | 'down' | 'none'
export type CheckSeverity = 'error' | 'warn' | 'info'

export const EDGE_ROLE_LABEL: Record<ResolvedEdgeRole, string> = {
  physical: '物理链路',
  logical: '逻辑链路',
  backup: '冗余备份',
}

/** 设备类型 → 默认纵向层级（与 AI 拓扑的 0~7 分层约定一致） */
const TYPE_LAYER: Record<string, number> = {
  network_cloud: 0,
  router: 1,
  firewall: 2,
  security: 2,
  switch: 3,
  access_device: 5,
  server: 6,
  wireless_ap: 7,
  terminal: 7,
  printer: 7,
}

/** 逻辑拓扑的层级语义：0 互联网出口 → 1 路由 → 2 防火墙 → 3 核心 → 4 汇聚 → 5 接入 → 6 服务器 → 7 终端 */
export function effectiveNodeLayer(node: TopoNode): number {
  const type = (node.device_type ?? '').trim().toLowerCase()
  const name = node.name ?? ''
  if (type === 'switch') {
    if (name.includes('核心')) return 3
    if (name.includes('汇聚')) return 4
    if (name.includes('接入')) return 5
  }
  if (node.layer && node.layer > 0) return node.layer
  if (type && TYPE_LAYER[type] !== undefined) return TYPE_LAYER[type]
  return node.layer ?? 3
}

/** 解析连线角色：显式 link_role 优先，auto 时按关联链路类型推断（隧道/VPN 类为逻辑链路） */
export function resolveEdgeRole(
  edge: Pick<TopoEdge, 'link_role' | 'is_decorative' | 'link_type'>,
): ResolvedEdgeRole {
  const role = edge.link_role
  if (role === 'physical' || role === 'logical' || role === 'backup') return role
  const type = (edge.link_type ?? '').toLowerCase()
  if (/tunnel|vpn|logical|virtual|vrf|overlay/.test(type)) return 'logical'
  return 'physical'
}

/** 解析带宽文本（10GE / 1Gbps / 1000M / 万兆 等）为 Mbps；端口名（GE0/0/1）返回 null */
export function parseBandwidthMbps(text?: string | null): number | null {
  if (!text) return null
  const raw = String(text).trim()
  if (!raw) return null
  if (/百兆/.test(raw)) return 100
  if (/千兆/.test(raw)) return 1000
  if (/万兆/.test(raw)) return 10000
  if (/[a-z]{2}\s*\d+\/\d+/i.test(raw)) return null
  const match = raw.toLowerCase().match(/(\d+(?:\.\d+)?)\s*(t|g|m|k)(?:b|bps|bit)?/)
  if (!match) return null
  const value = Number(match[1])
  if (!Number.isFinite(value) || value <= 0) return null
  const unit = match[2]
  const factor = unit === 't' ? 1_000_000 : unit === 'g' ? 1000 : unit === 'm' ? 1 : 0.001
  return value * factor
}

/** 带宽 → 线宽：带宽越大线越粗，让容量差异一眼可辨 */
export function edgeLineWidth(mbps: number | null): number {
  if (mbps === null) return 2
  if (mbps >= 100_000) return 5.5
  if (mbps >= 40_000) return 4.5
  if (mbps >= 10_000) return 3.6
  if (mbps >= 1000) return 2.8
  if (mbps >= 100) return 2
  return 2
}

/** 链路状态 → 视觉色调：down 红色告警，active 绿色正常，其余保持默认 */
export function edgeStatusTone(linkStatus?: string | null): EdgeStatusTone {
  const value = (linkStatus ?? '').trim().toLowerCase()
  if (!value) return 'none'
  if (/^(down|inactive|fault|error|offline|broken|failed)$/.test(value)) return 'down'
  if (/^(active|up|online|normal|ok)$/.test(value)) return 'up'
  return 'none'
}

export interface DesignIssue {
  key: string
  severity: CheckSeverity
  title: string
  detail: string
  nodeIds: number[]
}

export interface DesignCheckResult {
  issues: DesignIssue[]
  counts: { error: number; warn: number; info: number }
}

const isOutlet = (node: TopoNode): boolean => {
  const type = (node.device_type ?? '').toLowerCase()
  return type === 'network_cloud' || type === 'router'
}
const isFirewall = (node: TopoNode): boolean => (node.device_type ?? '').toLowerCase() === 'firewall'
const isInternal = (node: TopoNode): boolean => {
  const type = (node.device_type ?? '').toLowerCase()
  return ['switch', 'server', 'terminal', 'wireless_ap', 'printer', 'access_device'].includes(type)
}
const isCoreSwitch = (node: TopoNode): boolean =>
  (node.device_type ?? '').toLowerCase() === 'switch' && effectiveNodeLayer(node) === 3
const isCriticalType = (node: TopoNode): boolean => {
  const type = (node.device_type ?? '').toLowerCase()
  return ['router', 'firewall', 'switch', 'security'].includes(type)
}

/**
 * 对拓扑做轻量「设计体检」：单点、旁路、伪冗余、地址冲突、标注缺失等。
 * 仅基于当前画布上的节点与连线，不读写数据库。
 */
export function runDesignCheck(nodes: TopoNode[], edges: TopoEdge[]): DesignCheckResult {
  const devices = nodes.filter((n) => !n.is_group)
  const byId = new Map<number, TopoNode>(devices.map((n) => [n.id, n]))
  const validEdges = edges.filter((e) => (
    e.source_node_id !== e.target_node_id
    && byId.has(e.source_node_id)
    && byId.has(e.target_node_id)
  ))
  const adjacency = new Map<number, Set<number>>()
  devices.forEach((n) => adjacency.set(n.id, new Set()))
  validEdges.forEach((e) => {
    adjacency.get(e.source_node_id)?.add(e.target_node_id)
    adjacency.get(e.target_node_id)?.add(e.source_node_id)
  })
  const issues: DesignIssue[] = []

  // 1) 管理 IP 冲突
  const byIp = new Map<string, TopoNode[]>()
  devices.forEach((n) => {
    const ip = (n.device_ip ?? '').trim()
    if (!ip) return
    byIp.set(ip, [...(byIp.get(ip) ?? []), n])
  })
  byIp.forEach((list, ip) => {
    if (list.length < 2) return
    issues.push({
      key: `ip-dup-${ip}`,
      severity: 'error',
      title: '管理 IP 冲突',
      detail: `设备 ${list.map((n) => n.name).join('、')} 使用了相同的管理 IP ${ip}，会导致管理/路由异常。`,
      nodeIds: list.map((n) => n.id),
    })
  })

  // 2) 孤立设备
  const isolated = devices.filter((n) => (adjacency.get(n.id)?.size ?? 0) === 0 && !!n.device_type)
  if (isolated.length) {
    issues.push({
      key: 'isolated',
      severity: 'warn',
      title: '存在未连线的孤立设备',
      detail: `${isolated.map((n) => n.name).join('、')} 未与任何设备相连，无法体现其网络位置。`,
      nodeIds: isolated.map((n) => n.id),
    })
  }

  const outlets = devices.filter(isOutlet)
  const firewalls = devices.filter(isFirewall)

  // 3) 出口旁路：不经过防火墙即可从出口到达内部设备
  if (outlets.length && firewalls.length) {
    const firewallIds = new Set(firewalls.map((n) => n.id))
    const visited = new Set<number>(outlets.map((n) => n.id))
    const queue = [...visited]
    while (queue.length) {
      const current = queue.shift() as number
      for (const next of adjacency.get(current) ?? []) {
        if (firewallIds.has(next) || visited.has(next)) continue
        visited.add(next)
        queue.push(next)
      }
    }
    const leaked = devices.filter((n) => visited.has(n.id) && isInternal(n))
    if (leaked.length) {
      issues.push({
        key: 'firewall-bypass',
        severity: 'warn',
        title: '存在绕过防火墙的路径',
        detail: `出口区域未经防火墙即可到达 ${leaked.map((n) => n.name).join('、')}，建议业务流量统一经防火墙受控访问。`,
        nodeIds: [...outlets.map((n) => n.id), ...leaked.map((n) => n.id)],
      })
    }
  }

  // 4) 有出口但缺少防火墙
  if (outlets.length && !firewalls.length) {
    issues.push({
      key: 'no-firewall',
      severity: 'warn',
      title: '缺少边界防火墙',
      detail: '存在互联网出口/出口路由器，但拓扑中没有防火墙，内外网之间缺少访问控制。',
      nodeIds: outlets.map((n) => n.id),
    })
  }

  // 5) 关键设备单点部署
  const singleIds = new Set<number>()
  if (devices.length >= 4) {
    if (firewalls.length === 1) {
      singleIds.add(firewalls[0].id)
      issues.push({
        key: 'single-firewall',
        severity: 'warn',
        title: '防火墙单点部署',
        detail: `当前只有 1 台防火墙（${firewalls[0].name}），故障时内外网将中断，建议双机部署（主备/HA）。`,
        nodeIds: [firewalls[0].id],
      })
    }
    const cores = devices.filter(isCoreSwitch)
    if (cores.length === 1) {
      singleIds.add(cores[0].id)
      issues.push({
        key: 'single-core',
        severity: 'warn',
        title: '核心交换机单点部署',
        detail: `当前只有 1 台核心交换机（${cores[0].name}），建议双核心部署并配置堆叠/VRRP 与双上联。`,
        nodeIds: [cores[0].id],
      })
    }
  }

  // 6) 链路单点（割点）：移除该设备后拓扑分裂
  const candidates = devices.filter((n) => (
    !singleIds.has(n.id)
    && isCriticalType(n)
    && (adjacency.get(n.id)?.size ?? 0) >= 2
  ))
  if (devices.length >= 5) {
    for (const candidate of candidates) {
      const others = devices.filter((n) => n.id !== candidate.id)
      if (!others.length) continue
      const reached = new Set<number>()
      const start = others[0].id
      const queue = [start]
      reached.add(start)
      while (queue.length) {
        const current = queue.shift() as number
        for (const next of adjacency.get(current) ?? []) {
          if (next === candidate.id || reached.has(next)) continue
          // 仅沿仍在拓扑中的节点扩散
          if (!byId.has(next)) continue
          reached.add(next)
          queue.push(next)
        }
      }
      const disconnected = others.filter((n) => !reached.has(n.id) && (adjacency.get(n.id)?.size ?? 0) > 0)
      if (disconnected.length) {
        issues.push({
          key: `cut-${candidate.id}`,
          severity: 'warn',
          title: '链路单点瓶颈',
          detail: `${candidate.name} 是网络中的唯一通路，移除后 ${disconnected.map((n) => n.name).join('、')} 将与其余网络断开。`,
          nodeIds: [candidate.id],
        })
      }
    }
  }

  // 7) 并行链路（可能为聚合链路）
  const pairEdges = new Map<string, TopoEdge[]>()
  validEdges.forEach((e) => {
    const key = [e.source_node_id, e.target_node_id].sort((a, b) => a - b).join('-')
    pairEdges.set(key, [...(pairEdges.get(key) ?? []), e])
  })
  pairEdges.forEach((list) => {
    if (list.length < 2) return
    const a = byId.get(list[0].source_node_id)
    const b = byId.get(list[0].target_node_id)
    if (!a || !b) return
    issues.push({
      key: `parallel-${a.id}-${b.id}`,
      severity: 'info',
      title: '同一对设备存在多条并行链路',
      detail: `${a.name} ↔ ${b.name} 之间有 ${list.length} 条连线；若为链路聚合，请确认两端已配置 Eth-Trunk/LACP。`,
      nodeIds: [a.id, b.id],
    })
  })

  // 8) 双核心之间缺少直接互联
  const cores = devices.filter(isCoreSwitch)
  if (cores.length >= 2) {
    const hasCoreLink = validEdges.some((e) => {
      const s = e.source_node_id
      const t = e.target_node_id
      return isCoreSwitch(byId.get(s) as TopoNode) && isCoreSwitch(byId.get(t) as TopoNode)
    })
    if (!hasCoreLink) {
      issues.push({
        key: 'core-no-interconnect',
        severity: 'info',
        title: '双核心之间未直接互联',
        detail: `${cores.map((n) => n.name).join(' ↔ ')} 之间没有连线，建议配置堆叠/Peer-Link 或 Eth-Trunk 互联以提升可用性。`,
        nodeIds: cores.map((n) => n.id),
      })
    }
  }

  // 9) 建议配置缺失
  const missingConfig = devices.filter((n) => (
    n.node_type !== 'point' && !!n.device_type && !(n.config_note ?? '').trim()
  ))
  if (missingConfig.length) {
    const names = missingConfig.slice(0, 5).map((n) => n.name).join('、')
    issues.push({
      key: 'missing-config',
      severity: 'info',
      title: '部分设备缺少建议网络配置',
      detail: `${missingConfig.length} 台设备未标注建议配置：${names}${missingConfig.length > 5 ? ' 等' : ''}。`,
      nodeIds: missingConfig.map((n) => n.id),
    })
  }

  // 10) 物理链路缺少带宽标注
  const missingBandwidth = validEdges.filter((e) => {
    if (resolveEdgeRole(e) !== 'physical') return false
    const bw = e.bandwidth ?? e.notes ?? ''
    const mbps = parseBandwidthMbps(bw)
    if (mbps !== null) return false
    return e.is_decorative || !!e.link_id
  })
  if (missingBandwidth.length) {
    issues.push({
      key: 'missing-bandwidth',
      severity: 'info',
      title: '部分链路未标注带宽',
      detail: `${missingBandwidth.length} 条物理链路未标注带宽，建议在连线备注或链路台账填写（如 10GE、1Gbps）以体现链路容量。`,
      nodeIds: [],
    })
  }

  const order: Record<CheckSeverity, number> = { error: 0, warn: 1, info: 2 }
  issues.sort((a, b) => order[a.severity] - order[b.severity])
  const counts = {
    error: issues.filter((i) => i.severity === 'error').length,
    warn: issues.filter((i) => i.severity === 'warn').length,
    info: issues.filter((i) => i.severity === 'info').length,
  }
  return { issues, counts }
}
