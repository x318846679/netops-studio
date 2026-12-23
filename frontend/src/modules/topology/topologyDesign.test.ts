import assert from 'node:assert/strict'
import test from 'node:test'
import type { TopoEdge, TopoNode } from '../../types/topology'
import {
  edgeLineWidth,
  edgeStatusTone,
  effectiveNodeLayer,
  parseBandwidthMbps,
  resolveEdgeRole,
  runDesignCheck,
} from './topologyDesign.ts'

type NodeSeed = Partial<TopoNode> & { id: number; name: string }
const node = (seed: NodeSeed): TopoNode => ({
  topology_id: 1,
  device_id: seed.device_id ?? null,
  printer_id: null,
  icon_id: null,
  device_type: null,
  device_ip: null,
  site_id: null,
  status: null,
  connection_type: null,
  is_group: false,
  node_type: 'device',
  layer: 0,
  zone: null,
  pos_x: 0,
  pos_y: 0,
  width: null,
  height: null,
  notes: null,
  config_note: null,
  icon_path: null,
  device_name: null,
  printer_name: null,
  printer_ip: null,
  link_count: 0,
  interface_count: 0,
  interface_up_count: 0,
  interface_down_count: 0,
  ...seed,
} as TopoNode)

const edge = (id: number, source: number, target: number, seed: Partial<TopoEdge> = {}): TopoEdge => ({
  id,
  topology_id: 1,
  source_node_id: source,
  target_node_id: target,
  link_id: null,
  is_decorative: true,
  line_style: 'straight',
  link_role: 'auto',
  notes: null,
  link_name: null,
  link_type: null,
  bandwidth: null,
  link_status: null,
  source_port: null,
  target_port: null,
  port_label: null,
  ...seed,
} as TopoEdge)

test('层级语义：按设备类型与名称推断纵向层级', () => {
  assert.equal(effectiveNodeLayer(node({ id: 1, name: '互联网出口', device_type: 'network_cloud', layer: 0 })), 0)
  assert.equal(effectiveNodeLayer(node({ id: 2, name: '出口路由器', device_type: 'router', layer: 0 })), 1)
  assert.equal(effectiveNodeLayer(node({ id: 3, name: '核心交换机-01', device_type: 'switch', layer: 0 })), 3)
  assert.equal(effectiveNodeLayer(node({ id: 4, name: '汇聚交换机-A', device_type: 'switch', layer: 0 })), 4)
  assert.equal(effectiveNodeLayer(node({ id: 5, name: '接入交换机-01', device_type: 'switch', layer: 0 })), 5)
  assert.equal(effectiveNodeLayer(node({ id: 6, name: '服务器区', device_type: 'server', layer: 0 })), 6)
  assert.equal(effectiveNodeLayer(node({ id: 7, name: '办公终端', device_type: 'terminal', layer: 0 })), 7)
  assert.equal(effectiveNodeLayer(node({ id: 8, name: '交换机', device_type: 'switch', layer: 5 })), 5)
})

test('连线角色：显式角色优先，auto 按链路类型推断', () => {
  assert.equal(resolveEdgeRole(edge(1, 1, 2, { link_role: 'auto' })), 'physical')
  assert.equal(resolveEdgeRole(edge(2, 1, 2, { link_role: 'auto', link_type: 'vpn' })), 'logical')
  assert.equal(resolveEdgeRole(edge(3, 1, 2, { link_role: 'auto', link_type: 'ip_tunnel' })), 'logical')
  assert.equal(resolveEdgeRole(edge(4, 1, 2, { link_role: 'auto', link_type: 'physical' })), 'physical')
  assert.equal(resolveEdgeRole(edge(5, 1, 2, { link_role: 'backup' })), 'backup')
  assert.equal(resolveEdgeRole(edge(6, 1, 2, { link_role: 'logical' })), 'logical')
})

test('带宽解析：识别 10GE/1Gbps/千兆，忽略端口名', () => {
  assert.equal(parseBandwidthMbps('10GE'), 10000)
  assert.equal(parseBandwidthMbps('1Gbps'), 1000)
  assert.equal(parseBandwidthMbps('1000M'), 1000)
  assert.equal(parseBandwidthMbps('万兆'), 10000)
  assert.equal(parseBandwidthMbps('千兆'), 1000)
  assert.equal(parseBandwidthMbps('40G'), 40000)
  assert.equal(parseBandwidthMbps('GE0/0/1'), null)
  assert.equal(parseBandwidthMbps('GE1/0/24'), null)
  assert.equal(parseBandwidthMbps('双上联'), null)
  assert.equal(parseBandwidthMbps(''), null)
})

test('线宽随带宽增大，链路状态映射为色调', () => {
  assert.ok(edgeLineWidth(100000) > edgeLineWidth(10000))
  assert.ok(edgeLineWidth(10000) > edgeLineWidth(1000))
  assert.ok(edgeLineWidth(1000) >= edgeLineWidth(null))
  assert.equal(edgeStatusTone('active'), 'up')
  assert.equal(edgeStatusTone('down'), 'down')
  assert.equal(edgeStatusTone('fault'), 'down')
  assert.equal(edgeStatusTone(null), 'none')
})

test('设计体检：单防火墙/单核心/缺配置/缺带宽被识别', () => {
  const nodes = [
    node({ id: 1, name: '互联网出口', device_type: 'network_cloud', device_ip: '1.1.1.1' }),
    node({ id: 2, name: '出口路由器', device_type: 'router', device_ip: '1.1.1.2' }),
    node({ id: 3, name: '防火墙', device_type: 'firewall', device_ip: '10.0.0.1' }),
    node({ id: 4, name: '核心交换机-01', device_type: 'switch', layer: 3, device_ip: '10.0.0.2' }),
    node({ id: 5, name: '接入交换机-01', device_type: 'switch', layer: 5, device_ip: '10.0.0.3' }),
    node({ id: 6, name: '办公终端', device_type: 'terminal', device_ip: '10.0.1.1' }),
  ]
  const edges = [
    edge(1, 1, 2, { notes: '10GE' }),
    edge(2, 2, 3, { notes: '10GE' }),
    edge(3, 3, 4),
    edge(4, 4, 5, { notes: '10GE' }),
    edge(5, 5, 6, { notes: '1GE' }),
  ]
  const result = runDesignCheck(nodes, edges)
  const keys = result.issues.map((i) => i.key)
  assert.ok(keys.includes('single-firewall'))
  assert.ok(keys.includes('single-core'))
  assert.ok(keys.includes('missing-config'))
  // 3 条未标注带宽（3→4、4→5、5→6 中只有两条带 GE 标注）
  assert.ok(keys.includes('missing-bandwidth'))
  assert.equal(result.counts.warn >= 2, true)
  assert.equal(result.counts.error, 0)
})

test('设计体检：出口直连内部设备被判为绕过防火墙', () => {
  const nodes = [
    node({ id: 1, name: '出口路由器', device_type: 'router' }),
    node({ id: 2, name: '防火墙', device_type: 'firewall' }),
    node({ id: 3, name: '核心交换机', device_type: 'switch', layer: 3 }),
    node({ id: 4, name: '服务器区', device_type: 'server' }),
  ]
  const edges = [
    edge(1, 1, 2, { notes: '10GE' }),
    edge(2, 2, 3, { notes: '10GE' }),
    edge(3, 1, 4, { notes: '10GE' }),
  ]
  const result = runDesignCheck(nodes, edges)
  const bypass = result.issues.find((i) => i.key === 'firewall-bypass')
  assert.ok(bypass)
  assert.ok(bypass?.detail.includes('服务器区'))
})

test('设计体检：有出口无防火墙、IP 冲突、孤立设备、并行链路', () => {
  const nodes = [
    node({ id: 1, name: '出口路由器', device_type: 'router', device_ip: '192.168.1.1' }),
    node({ id: 2, name: '接入交换机', device_type: 'switch', device_ip: '192.168.1.1' }),
    node({ id: 3, name: '办公终端', device_type: 'terminal' }),
    node({ id: 4, name: '摄像头', device_type: 'terminal' }),
  ]
  const edges = [
    edge(1, 1, 2, { notes: '10GE' }),
    edge(2, 1, 2, { notes: '10GE' }),
    edge(3, 2, 3, { notes: '1GE' }),
  ]
  const result = runDesignCheck(nodes, edges)
  const keys = result.issues.map((i) => i.key)
  assert.ok(keys.includes('no-firewall'))
  assert.ok(keys.includes('ip-dup-192.168.1.1'))
  assert.ok(keys.includes('isolated'))
  assert.ok(keys.includes('parallel-1-2'))
  assert.equal(result.issues[0].severity, 'error')
})

test('设计体检：双防火墙双核心互联时不再报单点', () => {
  const nodes = [
    node({ id: 1, name: '出口路由器', device_type: 'router' }),
    node({ id: 2, name: '防火墙-01', device_type: 'firewall', config_note: 'x' }),
    node({ id: 3, name: '防火墙-02', device_type: 'firewall', config_note: 'x' }),
    node({ id: 4, name: '核心交换机-01', device_type: 'switch', layer: 3, config_note: 'x' }),
    node({ id: 5, name: '核心交换机-02', device_type: 'switch', layer: 3, config_note: 'x' }),
    node({ id: 6, name: '接入交换机-01', device_type: 'switch', layer: 5, config_note: 'x' }),
  ]
  const edges = [
    edge(1, 1, 2, { notes: '10GE' }),
    edge(2, 1, 3, { notes: '10GE' }),
    edge(3, 2, 4, { notes: '10GE' }),
    edge(4, 3, 5, { notes: '10GE' }),
    edge(5, 2, 5, { notes: '10GE' }),
    edge(6, 3, 4, { notes: '10GE' }),
    edge(7, 4, 5, { notes: '40GE', link_role: 'backup' }),
    edge(8, 4, 6, { notes: '10GE' }),
    edge(9, 5, 6, { notes: '10GE' }),
  ]
  const result = runDesignCheck(nodes, edges)
  const keys = result.issues.map((i) => i.key)
  assert.equal(keys.includes('single-firewall'), false)
  assert.equal(keys.includes('single-core'), false)
  assert.equal(keys.includes('firewall-bypass'), false)
  assert.equal(keys.includes('core-no-interconnect'), false)
})
