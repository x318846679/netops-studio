import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, Col, Descriptions, Drawer, Empty, Form, Input,
  List, message, Modal, Row, Select, Space, Table, Tabs, Tag, Typography, Timeline,
} from 'antd'
import { PlusOutlined, DeleteOutlined, ReloadOutlined, EditOutlined, WarningOutlined, CheckCircleOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { linksApi } from '@/api/links'
import { assetsApi } from '@/api/assets'
import { ipamApi } from '@/api/ipam'
import { apiErrorMessage } from '@/api/client'
import type { Link, LinkFault } from '@/types/links'
import { FAULT_SEVERITIES, LINK_STATUSES, LINK_TYPES } from '@/types/links'
import type { Device, DeviceInterface } from '@/types/assets'
import type { Vlan, Vrf } from '@/types/ipam'
import AiAssistant from '@/components/AiAssistant'

export default function Links() {
  const [links, setLinks] = useState<Link[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [typeFilter, setTypeFilter] = useState<string | undefined>()
  const [statusFilter, setStatusFilter] = useState<string | undefined>()
  const [loading, setLoading] = useState(false)

  const [devices, setDevices] = useState<Device[]>([])
  const [vlans, setVlans] = useState<Vlan[]>([])
  const [vrfs, setVrf] = useState<Vrf[]>([])

  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<Link | null>(null)
  const [detailId, setDetailId] = useState<number | null>(null)
  const [faultOpen, setFaultOpen] = useState(false)
  const [endpointOpen, setEndpointOpen] = useState(false)

  const [form] = Form.useForm()
  const [faultForm] = Form.useForm()
  const [endpointForm] = Form.useForm()
  const [selectedDevice, setSelectedDevice] = useState<number | null>(null)
  const [interfaces, setInterfaces] = useState<DeviceInterface[]>([])

  const [detail, setDetail] = useState<Link | null>(null)
  const [faults, setFaults] = useState<LinkFault[]>([])

  const endpointADeviceId = Form.useWatch('endpoint_a_device_id', form)
  const endpointAInterfaceId = Form.useWatch('endpoint_a_interface_id', form)
  const endpointBDeviceId = Form.useWatch('endpoint_b_device_id', form)
  const endpointBInterfaceId = Form.useWatch('endpoint_b_interface_id', form)
  const endpointAInterfaces = devices.find((d) => d.id === endpointADeviceId)?.interfaces ?? []
  const endpointBInterfaces = devices.find((d) => d.id === endpointBDeviceId)?.interfaces ?? []
  const endpointDisplayName = (deviceId?: number, interfaceId?: number) => {
    const device = devices.find((d) => d.id === deviceId)
    if (!device) return ''
    const iface = device.interfaces.find((i) => i.id === interfaceId)
    return iface ? `${device.name} ${iface.name}` : device.name
  }
  const suggestedEndpointName = endpointADeviceId && endpointAInterfaceId
    && endpointBDeviceId && endpointBInterfaceId
    ? `${endpointDisplayName(endpointADeviceId, endpointAInterfaceId)}至${endpointDisplayName(endpointBDeviceId, endpointBInterfaceId)}`
    : ''

  const load = useCallback(() => {
    setLoading(true)
    linksApi.list({ page, page_size: 20, keyword: keyword || undefined, link_type: typeFilter, status: statusFilter })
      .then((r) => { setLinks(r.items); setTotal(r.total) })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [page, keyword, typeFilter, statusFilter])

  const loadDetail = useCallback(() => {
    if (!detailId) { setDetail(null); setFaults([]); return }
    linksApi.get(detailId).then(setDetail).catch((e) => message.error(apiErrorMessage(e)))
    linksApi.faults(detailId).then(setFaults).catch((e) => message.error(apiErrorMessage(e)))
  }, [detailId])

  useEffect(() => { load() }, [load])
  useEffect(() => { loadDetail() }, [loadDetail])
  useEffect(() => {
    assetsApi.devices({ page: 1, page_size: 200 }).then((r) => setDevices(r.items)).catch(() => {})
    ipamApi.vlans().then(setVlans).catch(() => {})
    ipamApi.vrfs().then(setVrf).catch(() => {})
  }, [])

  const openForm = (link: Link | null) => {
    setEditing(link)
    if (link) {
      const endpointA = link.endpoints.find((ep) => ep.role === 'A')
      const endpointB = link.endpoints.find((ep) => ep.role === 'B')
      form.setFieldsValue({
        name: link.name, link_type: link.link_type, bandwidth: link.bandwidth,
        media: link.media, provider: link.provider, vlan_id: link.vlan_id,
        vrf_id: link.vrf_id, site_id: link.site_id, status: link.status,
        notes: link.notes, redundant_link_id: link.redundant_link_id,
        endpoint_a_device_id: endpointA?.device_id,
        endpoint_a_interface_id: endpointA?.interface_id ?? undefined,
        endpoint_b_device_id: endpointB?.device_id,
        endpoint_b_interface_id: endpointB?.interface_id ?? undefined,
      })
    } else {
      form.resetFields()
      form.setFieldsValue({
        link_type: 'physical', status: 'active',
        endpoint_a_device_id: undefined, endpoint_a_interface_id: undefined,
        endpoint_b_device_id: undefined, endpoint_b_interface_id: undefined,
      })
    }
    setFormOpen(true)
  }

  const syncEndpoint = async (
    linkId: number,
    role: 'A' | 'B',
    existing: Link['endpoints'][number] | undefined,
    deviceId: number | undefined,
    interfaceId: number | undefined,
  ) => {
    if (!deviceId) {
      if (existing) await linksApi.deleteEndpoint(linkId, existing.id)
      return
    }
    if (existing) {
      const nextInterfaceId = interfaceId ?? null
      if (existing.device_id !== deviceId || (existing.interface_id ?? null) !== nextInterfaceId) {
        await linksApi.updateEndpoint(linkId, existing.id, {
          device_id: deviceId, interface_id: nextInterfaceId,
        })
      }
      return
    }
    await linksApi.addEndpoint(linkId, {
      role, device_id: deviceId, interface_id: interfaceId ?? null,
    })
  }

  const submit = async () => {
    const values = await form.validateFields()
    if (values.endpoint_a_device_id && !values.endpoint_a_interface_id) {
      message.warning('请选择 A 端端口（如 GE0/0/1）')
      return
    }
    if (values.endpoint_b_device_id && !values.endpoint_b_interface_id) {
      message.warning('请选择 B 端端口（如 GE0/0/2）')
      return
    }
    const {
      endpoint_a_device_id: deviceA, endpoint_a_interface_id: interfaceA,
      endpoint_b_device_id: deviceB, endpoint_b_interface_id: interfaceB,
      ...basicValues
    } = values
    const parts = [
      deviceA ? endpointDisplayName(deviceA, interfaceA) : '',
      deviceB ? endpointDisplayName(deviceB, interfaceB) : '',
    ].filter(Boolean)
    const name = String(basicValues.name ?? '').trim() || parts.join('至')
    if (!name) {
      message.warning('请填写链路名称，或选择 A/B 两端的设备和端口')
      return
    }
    const payload = { ...basicValues, name }
    setLoading(true)
    try {
      const endpoints: Array<Record<string, unknown>> = []
      if (deviceA) endpoints.push({ role: 'A', device_id: deviceA, interface_id: interfaceA ?? null })
      if (deviceB) endpoints.push({ role: 'B', device_id: deviceB, interface_id: interfaceB ?? null })
      if (editing) {
        await linksApi.update(editing.id, payload)
        await syncEndpoint(editing.id, 'A', editing.endpoints.find((ep) => ep.role === 'A'), deviceA, interfaceA)
        await syncEndpoint(editing.id, 'B', editing.endpoints.find((ep) => ep.role === 'B'), deviceB, interfaceB)
        message.success('链路已更新')
      } else {
        await linksApi.create({ ...payload, endpoints })
        message.success('链路已创建')
      }
      setFormOpen(false)
      load()
    } finally { setLoading(false) }
  }

  const removeLink = (link: Link) => {
    linksApi.deleteCheck(link.id).then((check) => {
      if (!check.can_delete) {
        Modal.warning({
          title: '无法删除链路',
          content: <div>该链路存在以下关联：<ul>{check.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>请先解除关联。</div>,
          okText: '知道了',
        })
        return
      }
      Modal.confirm({
        title: `确认删除链路「${link.name}」？`,
        content: '端点与故障记录会一并删除。',
        okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
        onOk: async () => { await linksApi.remove(link.id); message.success('链路已删除'); load() },
      })
    })
  }

  const submitFault = async () => {
    if (!detailId) return
    const values = await faultForm.validateFields()
    try {
      await linksApi.addFault(detailId, values)
      message.success('故障已记录，链路状态已更新为「中断」')
      setFaultOpen(false)
      faultForm.resetFields()
      loadDetail(); load()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const resolveFaultRecord = (fault: LinkFault) => {
    if (!detailId) return
    Modal.confirm({
      title: '确认标记故障已解决？',
      content: fault.description ?? '无描述',
      okText: '解决', cancelText: '取消',
      onOk: async () => {
        try {
          await linksApi.resolveFault(detailId, fault.id, { link_status: 'active' })
          message.success('故障已解决')
          loadDetail(); load()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  const submitEndpoint = async () => {
    if (!detailId) return
    const values = await endpointForm.validateFields()
    try {
      await linksApi.addEndpoint(detailId, values)
      message.success('端点已添加')
      setEndpointOpen(false)
      endpointForm.resetFields()
      setSelectedDevice(null)
      loadDetail()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const removeEndpoint = (endpointId: number) => {
    if (!detailId) return
    Modal.confirm({
      title: '确认删除端点？', okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => { await linksApi.deleteEndpoint(detailId, endpointId); message.success('端点已删除'); loadDetail() },
    })
  }

  const loadInterfaces = (deviceId: number) => {
    setSelectedDevice(deviceId)
    const device = devices.find((d) => d.id === deviceId)
    setInterfaces(device?.interfaces ?? [])
  }

  const columns: ColumnsType<Link> = [
    { title: 'ID', dataIndex: 'id', width: 60 },
    { title: '链路名称', dataIndex: 'name', render: (v: string, r: Link) => <a onClick={() => setDetailId(r.id)}>{v}</a> },
    { title: '类型', dataIndex: 'link_type', render: (v: string) => <Tag color="blue">{LINK_TYPES[v] ?? v}</Tag> },
    {
      title: '端口端点', key: 'endpoints', render: (_: unknown, r: Link) => (
        <span style={{ fontSize: 12 }}>
          {r.endpoint_label
            ?? (r.endpoints.length
              ? r.endpoints.map((e) => `${e.device_name ?? e.device_id}${e.interface_name ? ' ' + e.interface_name : ''}`).join('至')
              : '-')}
        </span>
      ),
    },
    { title: '带宽', dataIndex: 'bandwidth', render: (v: string | null) => v ?? '-' },
    { title: '运营商', dataIndex: 'provider', render: (v: string | null) => v ?? '-' },
    {
      title: '状态', dataIndex: 'status',
      render: (v: string, r: Link) => (
        <Space size={4}>
          <Tag color={LINK_STATUSES[v]?.color ?? 'default'}>{LINK_STATUSES[v]?.label ?? v}</Tag>
          {r.active_fault_count > 0 && <Tag color="red"><WarningOutlined /> {r.active_fault_count} 故障</Tag>}
        </Space>
      ),
    },
    {
      title: '操作', key: 'action', width: 140,
      render: (_: unknown, r: Link) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openForm(r)}>编辑</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeLink(r)} />
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Row align="middle" justify="space-between" style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>链路管理</Typography.Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openForm(null)}>新建链路</Button>
          <AiAssistant module="links" />
        </Space>
      </Row>

      <Card>
        <Space style={{ marginBottom: 16 }} wrap>
          <Input.Search placeholder="搜索链路名称 / 运营商" allowClear value={keyword}
            onChange={(e) => { setKeyword(e.target.value); setPage(1) }} style={{ width: 260 }} />
          <Select allowClear placeholder="链路类型" style={{ width: 160 }} value={typeFilter}
            onChange={(v) => { setTypeFilter(v); setPage(1) }}
            options={Object.entries(LINK_TYPES).map(([value, label]) => ({ value, label }))} />
          <Select allowClear placeholder="状态筛选" style={{ width: 140 }} value={statusFilter}
            onChange={(v) => { setStatusFilter(v); setPage(1) }}
            options={Object.entries(LINK_STATUSES).map(([value, meta]) => ({ value, label: meta.label }))} />
        </Space>
        <Table dataSource={links} columns={columns} rowKey="id" loading={loading} size="middle"
          pagination={{ current: page, total, pageSize: 20, onChange: setPage, showTotal: (t) => `共 ${t} 条链路` }}
          locale={{ emptyText: '暂无链路，点击「新建链路」开始' }} />
      </Card>

      {/* 链路表单 */}
      <Modal title={editing ? `编辑链路 - ${editing.name}` : '新建链路'} open={formOpen}
        onCancel={() => setFormOpen(false)} onOk={submit} confirmLoading={loading} okText="保存" cancelText="取消" width={720}>
        <Form form={form} layout="vertical" initialValues={{ link_type: 'physical', status: 'active' }}
          onValuesChange={(changed) => {
            if ('endpoint_a_device_id' in changed) form.setFieldValue('endpoint_a_interface_id', undefined)
            if ('endpoint_b_device_id' in changed) form.setFieldValue('endpoint_b_interface_id', undefined)
          }}>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="name" label="链路名称"
              extra="留空时按 A/B 端口自动生成：设备A GE0/0/1至设备B GE0/0/2">
              <Input placeholder="例如：设备A GE0/0/1至设备B GE0/0/2" />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="link_type" label="链路类型" rules={[{ required: true }]}>
              <Select options={Object.entries(LINK_TYPES).map(([value, label]) => ({ value, label }))} />
            </Form.Item></Col>
            <Col span={24}>
              <Typography.Text strong>端口端点（A 至 B）</Typography.Text>
              <div style={{ fontSize: 12, color: '#888', margin: '4px 0 8px' }}>
                链路按「设备 + 端口」设置；拓扑中仅显示端口，如 GE0/0/1至GE0/0/2。
              </div>
            </Col>
            <Col span={12}><Form.Item name="endpoint_a_device_id" label="A 端设备">
              <Select allowClear showSearch optionFilterProp="label" placeholder="选择 A 端设备"
                options={devices.map((d) => ({ value: d.id, label: `${d.name} (${d.management_ip ?? '无 IP'})` }))} />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="endpoint_a_interface_id" label="A 端端口">
              <Select allowClear showSearch optionFilterProp="label"
                disabled={!endpointADeviceId}
                placeholder={endpointADeviceId ? '选择端口，如 GE0/0/1' : '请先选择 A 端设备'}
                options={endpointAInterfaces.map((i) => ({ value: i.id, label: i.name }))} />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="endpoint_b_device_id" label="B 端设备">
              <Select allowClear showSearch optionFilterProp="label" placeholder="选择 B 端设备"
                options={devices.map((d) => ({ value: d.id, label: `${d.name} (${d.management_ip ?? '无 IP'})` }))} />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="endpoint_b_interface_id" label="B 端端口">
              <Select allowClear showSearch optionFilterProp="label"
                disabled={!endpointBDeviceId}
                placeholder={endpointBDeviceId ? '选择端口，如 GE0/0/2' : '请先选择 B 端设备'}
                options={endpointBInterfaces.map((i) => ({ value: i.id, label: i.name }))} />
            </Form.Item></Col>
            {suggestedEndpointName && (
              <Col span={24}>
                <Alert type="info" showIcon style={{ marginBottom: 12 }}
                  message={`端口标识：${suggestedEndpointName}`} />
              </Col>
            )}
            <Col span={12}><Form.Item name="bandwidth" label="带宽"><Input placeholder="例如：100Mbps / 10Gbps" /></Form.Item></Col>
            <Col span={12}><Form.Item name="media" label="介质"><Input placeholder="例如：光纤 / 双绞线" /></Form.Item></Col>
            <Col span={12}><Form.Item name="provider" label="运营商"><Input placeholder="例如：中国电信" /></Form.Item></Col>
            <Col span={12}><Form.Item name="status" label="状态" rules={[{ required: true }]}>
              <Select options={Object.entries(LINK_STATUSES).map(([value, meta]) => ({ value, label: meta.label }))} />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="vlan_id" label="VLAN"><Select allowClear options={vlans.map((v) => ({ value: v.id, label: `VLAN ${v.vlan_id} - ${v.name}` }))} /></Form.Item></Col>
            <Col span={12}><Form.Item name="vrf_id" label="VRF"><Select allowClear options={vrfs.map((v) => ({ value: v.id, label: v.name }))} /></Form.Item></Col>
            <Col span={24}><Form.Item name="notes" label="备注"><Input.TextArea rows={2} /></Form.Item></Col>
          </Row>
        </Form>
        {!editing && <Alert type="info" showIcon style={{ marginTop: 8 }} message="保存后可在链路详情中添加故障记录；端口端点也可在上方直接设置" />}
      </Modal>

      {/* 链路详情抽屉 */}
      <Drawer title={detail ? `链路详情 - ${detail.name}` : '链路详情'} open={!!detailId}
        onClose={() => setDetailId(null)} width={760} destroyOnClose>
        {detail && (
          <Tabs items={[
            {
              key: 'basic', label: '基本信息',
              children: (
                <Descriptions bordered column={2} size="small">
                  <Descriptions.Item label="链路名称" span={2}>{detail.name}</Descriptions.Item>
                  <Descriptions.Item label="端口标识" span={2}>{detail.endpoint_label ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="类型">{LINK_TYPES[detail.link_type] ?? detail.link_type}</Descriptions.Item>
                  <Descriptions.Item label="状态"><Tag color={LINK_STATUSES[detail.status]?.color}>{LINK_STATUSES[detail.status]?.label ?? detail.status}</Tag></Descriptions.Item>
                  <Descriptions.Item label="带宽">{detail.bandwidth ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="介质">{detail.media ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="运营商">{detail.provider ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="VLAN">{detail.vlan_name ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="VRF">{detail.vrf_name ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="冗余链路">{detail.redundant_link_name ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="备注" span={2}>{detail.notes ?? '-'}</Descriptions.Item>
                </Descriptions>
              ),
            },
            {
              key: 'endpoints', label: `端点 (${detail.endpoints.length})`,
              children: (
                <div>
                  <Button type="primary" size="small" icon={<PlusOutlined />} style={{ marginBottom: 12 }}
                    disabled={detail.endpoints.length >= 2} onClick={() => { endpointForm.resetFields(); setEndpointOpen(true) }}>添加端点</Button>
                  {detail.endpoints.length ? (
                    <List dataSource={detail.endpoints} renderItem={(ep) => (
                      <List.Item actions={[<Button key="d" type="link" size="small" danger onClick={() => removeEndpoint(ep.id)}>删除</Button>]}>
                        <List.Item.Meta
                          title={<span><Tag color={ep.role === 'A' ? 'blue' : 'green'}>端点 {ep.role}</Tag>{ep.device_name ?? ep.device_id}{ep.interface_name ? ` ${ep.interface_name}` : ''}</span>}
                          description={ep.device_ip ?? ''}
                        />
                      </List.Item>
                    )} />
                  ) : <Empty description="暂无端点" />}
                </div>
              ),
            },
            {
              key: 'faults', label: `故障记录 (${faults.length})`,
              children: (
                <div>
                  <Button type="primary" size="small" icon={<WarningOutlined />} style={{ marginBottom: 12 }}
                    onClick={() => { faultForm.resetFields(); faultForm.setFieldsValue({ severity: 'major' }); setFaultOpen(true) }}>记录故障</Button>
                  {faults.length ? (
                    <Timeline items={faults.map((f) => ({
                      color: f.resolved_at ? 'green' : 'red',
                      children: (
                        <div>
                          <div><Tag color={f.resolved_at ? 'success' : 'error'}>{FAULT_SEVERITIES[f.severity] ?? f.severity}</Tag>{f.description ?? '无描述'}</div>
                          <div style={{ fontSize: 12, color: '#888' }}>开始: {f.started_at ?? '-'} {f.resolved_at ? ` | 解决: ${f.resolved_at}` : ''}</div>
                          {!f.resolved_at && <Button type="link" size="small" icon={<CheckCircleOutlined />} onClick={() => resolveFaultRecord(f)}>标记解决</Button>}
                        </div>
                      ),
                    }))} />
                  ) : <Empty description="暂无故障记录" />}
                </div>
              ),
            },
          ]} />
        )}
      </Drawer>

      {/* 故障表单 */}
      <Modal title="记录链路故障" open={faultOpen} onCancel={() => setFaultOpen(false)} onOk={submitFault} okText="记录" cancelText="取消">
        <Form form={faultForm} layout="vertical">
          <Form.Item name="severity" label="严重程度" rules={[{ required: true }]}>
            <Select options={Object.entries(FAULT_SEVERITIES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="description" label="故障描述"><Input.TextArea rows={3} placeholder="例如：链路中断，运营商报障中" /></Form.Item>
        </Form>
      </Modal>

      {/* 端点表单 */}
      <Modal title="添加链路端点" open={endpointOpen} onCancel={() => setEndpointOpen(false)} onOk={submitEndpoint} okText="添加" cancelText="取消">
        <Form form={endpointForm} layout="vertical">
          <Form.Item name="role" label="端点角色" rules={[{ required: true }]} initialValue="A">
            <Select options={[{ value: 'A', label: 'A 端' }, { value: 'B', label: 'B 端' }]} />
          </Form.Item>
          <Form.Item name="device_id" label="设备" rules={[{ required: true }]}>
            <Select showSearch optionFilterProp="label" onChange={loadInterfaces}
              options={devices.map((d) => ({ value: d.id, label: `${d.name} (${d.management_ip ?? '无 IP'})` }))} />
          </Form.Item>
          <Form.Item name="interface_id" label="接口（可选）">
            <Select allowClear placeholder={selectedDevice ? '选择接口' : '请先选择设备'}
              disabled={!selectedDevice}
              options={interfaces.map((i) => ({ value: i.id, label: i.name }))} />
          </Form.Item>
          <Form.Item name="notes" label="备注"><Input /></Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
