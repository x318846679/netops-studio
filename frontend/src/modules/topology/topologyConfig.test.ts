import assert from 'node:assert/strict'
import test from 'node:test'
import {
  configToMarkdown, detectConfigCategory, deviceTypeLabel, groupConfigsByLayer,
  groupItemsByCategory, parseConfigItems,
} from './topologyConfig.ts'
import type { TopoNode } from '@/types/topology'

function node(id: number, name: string, config_note: string, layer = 3): TopoNode {
  return {
    id, topology_id: 1, device_id: null, printer_id: null, icon_id: null,
    name, device_type: 'switch', device_ip: '10.0.0.1', site_id: null,
    status: null, connection_type: null, is_group: false, node_type: 'device',
    layer, zone: '核心区', pos_x: 0, pos_y: 0, width: null, height: null,
    notes: null, config_note, icon_path: null, device_name: null, printer_name: null,
    printer_ip: null, link_count: 0, interface_count: 0, interface_up_count: 0,
    interface_down_count: 0,
  }
}

test('配置文本拆分为带分类标签的有序步骤', () => {
  const items = parseConfigItems(
    '配置管理 VLAN 与 Loopback0；与汇聚做 Eth-Trunk 互联；运行 OSPF Area 0；按最小权限配置安全策略；开启日志审计',
  )
  assert.equal(items.length, 5)
  assert.deepEqual(items.map((i) => i.index), [1, 2, 3, 4, 5])
  assert.deepEqual(items.map((i) => i.category), ['vlan', 'redundancy', 'routing', 'security', 'ops'])
})

test('分类识别优先级：冗余优先于 VLAN，安全优先于路由', () => {
  assert.equal(detectConfigCategory('与核心双机 VRRP 冗余并配置 Eth-Trunk'), 'redundancy')
  assert.equal(detectConfigCategory('OSPF 区域间启用 ACL 过滤'), 'security')
  assert.equal(detectConfigCategory('配置 DHCP 地址池与网关'), 'address')
  assert.deepEqual(parseConfigItems('  '), [])
})

test('配置条目按类别归并，顺序稳定', () => {
  const items = parseConfigItems('运行 OSPF Area 0；配置管理 VLAN；按最小权限配置 ACL；开启日志审计；为终端分配 DHCP 地址与网关')
  const sections = groupItemsByCategory(items)
  assert.deepEqual(sections.map((s) => s.category), ['address', 'vlan', 'routing', 'security', 'ops'])
  assert.equal(sections[0].items[0].category, 'address')
  assert.equal(deviceTypeLabel('switch'), '交换机')
  assert.equal(deviceTypeLabel(null), '示意设备')
})

test('按层级分组并输出 Markdown 手册', () => {
  const nodes = [
    node(1, '核心交换机-01', '配置管理 VLAN；运行 OSPF Area 0', 3),
    node(2, '接入交换机-01', '按部门划分接入 VLAN；开启端口安全', 5),
    node(3, '区域分组', '分组不应出现在配置清单', 3),
  ]
  nodes[2].is_group = true
  const groups = groupConfigsByLayer(nodes)
  assert.deepEqual(groups.map((g) => g.title), ['核心层', '接入 / 负载均衡'])
  assert.equal(groups[0].entries.length, 1)
  assert.equal(groups[0].entries[0].items.length, 2)

  const md = configToMarkdown(nodes)
  assert.match(md, /^# 设备建议配置清单/)
  assert.match(md, /## 核心层/)
  assert.match(md, /### 核心交换机-01（10\.0\.0\.1 · 核心区）/)
  assert.match(md, /1\. 配置管理 VLAN/)
  assert.doesNotMatch(md, /区域分组/)
})
