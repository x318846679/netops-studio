import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Descriptions, Empty, Form, Input, InputNumber, Modal, Select, Space, Tag, message } from 'antd'
import { ApiOutlined, DeleteOutlined, DesktopOutlined, LinkOutlined } from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { printersApi } from '@/api/printers'
import { apiErrorMessage } from '@/api/client'
import type { TopoEdge, TopoNode } from '@/types/topology'
import { EDGE_LINK_ROLES } from '@/types/topology'
import type { DeviceInterface, Icon } from '@/types/assets'
import type { Printer } from '@/types/printers'

const VIRTUAL_DEVICE_TYPES = [
  { value: 'router', label: '路由器' },
  { value: 'switch', label: '交换机' },
  { value: 'firewall', label: '防火墙' },
  { value: 'server', label: '服务器' },
  { value: 'wireless_ap', label: '无线AP' },
  { value: 'security', label: '安全设备' },
  { value: 'access_device', label: '接入设备' },
  { value: 'network_cloud', label: '互联网/云' },
  { value: 'terminal', label: '终端' },
  { value: 'printer', label: '打印机' },
]

interface Props {
  topoId: number
  node: TopoNode | null
  edge: TopoEdge | null
  nodes?: TopoNode[]
  icons?: Icon[]
  onChanged: () => void
  onDeleted?: () => void
  onRemoteLogin?: (node: TopoNode) => void
  onShowInterfaces?: (node: TopoNode) => void
}

export default function NodePropertyPanel({
  topoId, node, edge, nodes = [], icons = [], onChanged, onDeleted, onRemoteLogin, onShowInterfaces,
}: Props) {
  const [form] = Form.useForm()
  const [saving, setSaving] = useState(false)
  const [printers, setPrinters] = useState<Printer[]>([])
  const [sourceIfaces, setSourceIfaces] = useState<DeviceInterface[]>([])
  const [targetIfaces, setTargetIfaces] = useState<DeviceInterface[]>([])
  const [sourceIfaceId, setSourceIfaceId] = useState<number | null>(null)
  const [targetIfaceId, setTargetIfaceId] = useState<number | null>(null)
  const [portsSaving, setPortsSaving] = useState(false)
  const isPoint = !!node && node.node_type === 'point'
  const isPrinter = !!node && node.node_type === 'printer'
  const isVirtual = !!node && !node.is_group && node.node_type === 'device' && !node.device_id
  const terminalIcons = icons.filter((i) => i.category === 'terminal' || i.file_path.startsWith('terminal/'))
  // 示意设备图标选项：优先当前类型的图标，避免几百个图标全量铺开
  const virtualIconOptions = useMemo(() => {
    const matched = icons.filter((i) => (i.device_type ?? '') === (node?.device_type ?? ''))
    const list = matched.length ? matched : icons
    return list.slice(0, 60).map((icon) => ({ value: icon.id, label: icon.name_zh ?? icon.icon_id }))
  }, [icons, node?.device_type])

  useEffect(() => {
    printersApi.list().then(setPrinters).catch(() => setPrinters([]))
  }, [])

  const srcNode = edge ? nodes.find((n) => n.id === edge.source_node_id) : null
  const tgtNode = edge ? nodes.find((n) => n.id === edge.target_node_id) : null
  const canBindPorts = !!(edge && srcNode?.device_id && tgtNode?.device_id)

  useEffect(() => {
    if (!edge || !canBindPorts) {
      setSourceIfaces([])
      setTargetIfaces([])
      setSourceIfaceId(null)
      setTargetIfaceId(null)
      return
    }
    let alive = true
    void Promise.all([
      topologyApi.nodeInterfaces(topoId, edge.source_node_id),
      topologyApi.nodeInterfaces(topoId, edge.target_node_id),
    ]).then(([s, t]) => {
      if (!alive) return
      setSourceIfaces(s.items)
      setTargetIfaces(t.items)
      setSourceIfaceId(s.items.find((i) => i.name === edge.source_port)?.id ?? null)
      setTargetIfaceId(t.items.find((i) => i.name === edge.target_port)?.id ?? null)
    }).catch(() => {
      if (!alive) return
      setSourceIfaces([])
      setTargetIfaces([])
    })
    return () => { alive = false }
  }, [edge, canBindPorts, topoId])

  const savePorts = async () => {
    if (!edge) return
    setPortsSaving(true)
    try {
      await topologyApi.bindEdgePorts(topoId, edge.id, {
        source_interface_id: sourceIfaceId,
        target_interface_id: targetIfaceId,
      })
      message.success(sourceIfaceId && targetIfaceId ? '端口级连接已绑定并同步链路台账' : '端口绑定已更新')
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setPortsSaving(false)
    }
  }

  useEffect(() => {
    if (node) {
      form.setFieldsValue({
        name: node.name, layer: node.layer, zone: node.zone,
        status: node.status, connection_type: node.connection_type, notes: node.notes,
        config_note: node.config_note ?? undefined,
        printer_id: node.printer_id ?? undefined,
        icon_id: node.icon_id ?? undefined,
        device_type: node.device_type ?? undefined,
        device_ip: node.device_ip ?? undefined,
        width: node.width ?? (node.is_group ? 140 : undefined),
        height: node.height ?? (node.is_group ? 60 : undefined),
      })
    } else if (edge) {
      form.setFieldsValue({
        notes: edge.notes,
        line_style: edge.line_style ?? 'straight',
        link_role: edge.link_role ?? 'auto',
      })
    }
  }, [node, edge, form])

  const save = async () => {
    if (!node) return
    const values = await form.validateFields()
    if (node.node_type !== 'printer') delete values.printer_id
    setSaving(true)
    try {
      await topologyApi.updateNode(topoId, node.id, values)
      message.success('节点属性已保存')
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setSaving(false) }
  }

  const deleteNode = () => {
    if (!node) return
    const isGroup = node.is_group
    const label = isGroup ? '区域' : isPoint ? '点位' : isPrinter ? '打印机' : isVirtual ? '示意设备' : '设备'
    Modal.confirm({
      title: `确认从拓扑删除${label}「${node.name}」？`,
      content: isGroup || isPoint
        ? '会同时删除该节点关联的连线，不影响其它节点。'
        : isPrinter
          ? '会同时删除该打印机在拓扑中的连线，但不会删除打印机台账。'
          : isVirtual
            ? '会同时删除该示意设备在拓扑中的连线；它没有关联真实资产，不会影响任何设备。'
            : '会同时删除该设备在拓扑中的连线，但不会删除设备资产。',
      okText: isGroup ? '删除区域' : isPoint ? '删除点位' : isPrinter ? '移除打印机' : '移除设备',
      okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await topologyApi.removeNode(topoId, node.id)
          message.success(isGroup ? '区域已删除' : isPoint ? '点位已删除' : isPrinter ? '打印机已从拓扑移除' : '设备已从拓扑移除')
          onDeleted?.()
          onChanged()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  const saveEdge = async () => {
    if (!edge) return
    const values = await form.validateFields()
    setSaving(true)
    try {
      await topologyApi.updateEdge(topoId, edge.id, {
        notes: values.notes,
        line_style: values.line_style,
        link_role: values.link_role ?? 'auto',
      })
      message.success('连线属性已保存')
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setSaving(false) }
  }

  const deleteEdge = () => {
    if (!edge) return
    Modal.confirm({
      title: `确认删除连线 #${edge.id}？`,
      content: '只删除拓扑中的连线，不影响关联的真实链路。',
      okText: '删除连线', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await topologyApi.removeEdge(topoId, edge.id)
          message.success('连线已删除')
          onDeleted?.()
          onChanged()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  if (node) {
    return (
      <Card title="节点属性" size="small">
        <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
          <Descriptions.Item label="节点 ID">{node.id}</Descriptions.Item>
          <Descriptions.Item label="类型">
            {node.is_group
              ? <Tag color="blue">分组/区域（房间）</Tag>
              : isPrinter
                ? <Tag color="purple">打印机</Tag>
                : isPoint
                  ? <Tag color="orange">终端点位</Tag>
                  : isVirtual
                    ? <Tag color="cyan">示意设备（未关联资产）</Tag>
                    : <Tag color="green">真实设备</Tag>}
          </Descriptions.Item>
          {!node.is_group && !isPoint && !isPrinter && !isVirtual && <>
            <Descriptions.Item label="设备 ID">{node.device_id}</Descriptions.Item>
            <Descriptions.Item label="设备名称">{node.device_name ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="管理 IP">{node.device_ip ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="链路数">{node.link_count}</Descriptions.Item>
            <Descriptions.Item label="接口数量">
              <Space size={4} wrap>
                <Tag color="blue">共 {node.interface_count ?? 0} 个</Tag>
                <Tag color="success">UP {node.interface_up_count ?? 0}</Tag>
                <Tag color="error">DOWN {node.interface_down_count ?? 0}</Tag>
              </Space>
            </Descriptions.Item>
          </>}
          {isVirtual && <>
            <Descriptions.Item label="资产关联">未关联（仅用于绘图）</Descriptions.Item>
            <Descriptions.Item label="链路数">{node.link_count}</Descriptions.Item>
          </>}
          {isPrinter && <>
            <Descriptions.Item label="打印机 ID">{node.printer_id}</Descriptions.Item>
            <Descriptions.Item label="打印机名称">{node.printer_name ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="打印机 IP">{node.printer_ip ?? node.device_ip ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="链路数">{node.link_count}</Descriptions.Item>
          </>}
        </Descriptions>
        <Form form={form} layout="vertical" size="small">
          <Form.Item name="name" label={node.is_group ? '区域名称' : isPoint ? '点位名称' : '显示名称'}
            rules={[{ required: true, whitespace: true, message: node.is_group ? '请输入区域名称' : isPoint ? '请输入点位名称' : '请输入显示名称' }]}>
            <Input maxLength={128} />
          </Form.Item>
          {!node.is_group && node.node_type === 'device' && (
            <Form.Item
              name="config_note"
              label="建议网络配置"
              tooltip="汇总在工具栏「配置手册」中，支持按层级查看、分类展示、搜索与复制；例如 VLAN/网关/路由协议/安全策略"
            >
              <Input.TextArea
                rows={4}
                maxLength={240}
                showCount
                placeholder="例如：配置管理 VLAN 与 Loopback0；VLANIF 作业务网关；OSPF Area 0。"
              />
            </Form.Item>
          )}
          {isPrinter && (
            <Form.Item name="printer_id" label="关联打印机"
              rules={[{ required: true, message: '请选择打印机' }]}>
              <Select
                showSearch
                optionFilterProp="label"
                placeholder="选择打印机"
                options={printers.map((p) => ({
                  value: p.id,
                  label: `${p.name}${p.ip ? ` · ${p.ip}` : ''}`,
                }))}
              />
            </Form.Item>
          )}
          {isPoint && (
            <Form.Item name="icon_id" label="终端图标">
              <Select
                allowClear
                placeholder="选择终端图标"
                options={terminalIcons.map((icon) => ({
                  value: icon.id,
                  label: `${icon.name_zh ?? icon.icon_id}`,
                }))}
              />
            </Form.Item>
          )}
          {isVirtual && (
            <>
              <Form.Item name="device_type" label="设备类型">
                <Select allowClear placeholder="选择设备类型" options={VIRTUAL_DEVICE_TYPES} />
              </Form.Item>
              <Form.Item name="device_ip" label="管理 IP">
                <Input maxLength={64} placeholder="例如：10.0.0.1（可留空）" />
              </Form.Item>
              <Form.Item name="icon_id" label="图标">
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  placeholder="选择图标"
                  options={virtualIconOptions}
                />
              </Form.Item>
            </>
          )}
          {node.is_group && (
            <>
              <Form.Item name="width" label="宽度"><InputNumber min={60} max={4000} style={{ width: '100%' }} /></Form.Item>
              <Form.Item name="height" label="高度"><InputNumber min={40} max={4000} style={{ width: '100%' }} /></Form.Item>
            </>
          )}
          <Form.Item name="layer" label="层级"><InputNumber min={0} style={{ width: '100%' }} /></Form.Item>
          <Form.Item name="zone" label="所属区域"><Input /></Form.Item>
          <Form.Item name="status" label="状态">
            <Select allowClear options={['online', 'offline', 'unknown', 'maintenance'].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="notes" label="备注"><Input.TextArea rows={2} /></Form.Item>
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            <Button type="primary" block loading={saving} onClick={save}>保存属性</Button>
            {!node.is_group && node.device_id && (
              <Button block icon={<ApiOutlined />} onClick={() => onShowInterfaces?.(node)}>
                查看接口视图
              </Button>
            )}
            {!node.is_group && node.device_id && (
              <Button block icon={<DesktopOutlined />} onClick={() => onRemoteLogin?.(node)}>
                远程登录
              </Button>
            )}
            <Button danger block icon={<DeleteOutlined />} onClick={deleteNode}>
              {node.is_group ? '删除区域' : isPoint ? '删除点位' : isPrinter ? '从拓扑移除打印机' : '从拓扑移除设备'}
            </Button>
          </Space>
        </Form>
        <div style={{ marginTop: 12, fontSize: 11, color: '#888' }}>
          {node.is_group
            ? '提示：区域作为房间始终显示在设备下方；可拖动四角控制点拉伸尺寸，双击或右键重命名，尺寸与位置自动保存。'
            : isPoint
              ? '提示：终端点位用于室内布局标记（如 PC、摄像头），无需关联设备资产；拖动调整位置，双击或右键可重命名。'
              : isPrinter
                ? '提示：打印机节点关联打印机台账，可在上方切换关联打印机；拖动调整位置，双击或右键可重命名。'
                : isVirtual
                  ? '提示：示意设备仅用于绘制拓扑，不关联真实资产、不能远程登录；可修改名称、类型、IP 与图标，双击或右键可重命名。'
                  : '提示：拖拽节点可调整位置，位置会自动保存。右键节点或使用上方按钮可删除，双击节点可直接登录。'}
        </div>
      </Card>
    )
  }

  if (edge) {
    return (
      <Card title="连线属性" size="small">
        <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
          <Descriptions.Item label="连线 ID">{edge.id}</Descriptions.Item>
          <Descriptions.Item label="起点节点">{edge.source_node_id}</Descriptions.Item>
          <Descriptions.Item label="终点节点">{edge.target_node_id}</Descriptions.Item>
          <Descriptions.Item label="关联链路">{edge.link_name ?? (edge.is_decorative ? '装饰连线' : '-')}</Descriptions.Item>
          <Descriptions.Item label="端口">{edge.port_label ?? '-'}</Descriptions.Item>
          <Descriptions.Item label="链路类型">{edge.link_type ?? '-'}</Descriptions.Item>
          <Descriptions.Item label="带宽">{edge.bandwidth ?? '-'}</Descriptions.Item>
          <Descriptions.Item label="连线样式">{edge.line_style === 'orthogonal' ? '直角折线' : '直线'}</Descriptions.Item>
          <Descriptions.Item label="连线角色">
            {EDGE_LINK_ROLES.find((r) => r.value === (edge.link_role ?? 'auto'))?.label ?? '自动判断'}
          </Descriptions.Item>
        </Descriptions>
        <Form form={form} layout="vertical" size="small">
          <Form.Item name="line_style" label="连线样式">
            <Select options={[
              { value: 'straight', label: '直线（默认）' },
              { value: 'orthogonal', label: '直角折线' },
            ]} />
          </Form.Item>
          <Form.Item
            name="link_role"
            label="连线角色"
            tooltip="物理链路=设备间网线/光纤（无箭头，按带宽加粗）；逻辑链路=流量/路由/隧道（带箭头）；冗余备份=主备或备份链路（橙色虚线）"
          >
            <Select options={EDGE_LINK_ROLES} />
          </Form.Item>
          <Form.Item name="notes" label="备注"><Input.TextArea rows={3} /></Form.Item>
        </Form>
        {edge && (
          <div style={{ borderTop: '1px solid #f0f0f0', paddingTop: 12, marginTop: 4 }}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
              <LinkOutlined style={{ marginRight: 6, color: '#1677ff' }} />
              端口级连接
            </div>
            {canBindPorts ? (
              <>
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  style={{ width: '100%', marginBottom: 8 }}
                  placeholder="选择起点设备接口"
                  value={sourceIfaceId}
                  onChange={setSourceIfaceId}
                  options={sourceIfaces.map((i) => ({
                    value: i.id,
                    label: `${i.name}${i.description ? ` · ${i.description}` : ''}`,
                  }))}
                />
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  style={{ width: '100%', marginBottom: 8 }}
                  placeholder="选择终点设备接口"
                  value={targetIfaceId}
                  onChange={setTargetIfaceId}
                  options={targetIfaces.map((i) => ({
                    value: i.id,
                    label: `${i.name}${i.description ? ` · ${i.description}` : ''}`,
                  }))}
                />
                <Button
                  block
                  icon={<LinkOutlined />}
                  loading={portsSaving}
                  onClick={() => void savePorts()}
                >
                  绑定端口（校验占用并同步链路台账）
                </Button>
              </>
            ) : (
              <div style={{ fontSize: 11, color: '#8c8c8c' }}>
                仅两端均关联真实设备的连线支持端口级绑定；示意设备可在「备注」中填写端口标签。
              </div>
            )}
          </div>
        )}
        <Space direction="vertical" size={8} style={{ width: '100%', marginTop: 12 }}>
          <Button type="primary" block loading={saving} onClick={saveEdge}>保存属性</Button>
          <Button danger block icon={<DeleteOutlined />} onClick={deleteEdge}>删除连线</Button>
        </Space>
      </Card>
    )
  }

  return <Card title="属性面板" size="small"><Empty description="点击画布上的节点或连线查看属性" image={Empty.PRESENTED_IMAGE_SIMPLE} /></Card>
}
