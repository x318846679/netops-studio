import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Badge, Button, Card, Col, Descriptions, Drawer, Empty, Form, Input,
  InputNumber, List, message, Modal, Progress, Row, Select, Space, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import { PlusOutlined, DeleteOutlined, ReloadOutlined, DatabaseOutlined, ApartmentOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { racksApi } from '@/api/racks'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { Installation, PowerUnit, Rack, RackView, Room, SiteNode } from '@/types/racks'
import type { Device } from '@/types/assets'
import AiAssistant from '@/components/AiAssistant'
import SiteSelect from '@/components/SiteSelect'

export default function Racks() {
  const [sites, setSites] = useState<SiteNode[]>([])
  const [rooms, setRooms] = useState<Room[]>([])
  const [racks, setRacks] = useState<Rack[]>([])
  const [selectedSite, setSelectedSite] = useState<number | undefined>()
  const [selectedRoom, setSelectedRoom] = useState<number | undefined>()

  const [rackView, setRackView] = useState<RackView | null>(null)
  const [installations, setInstallations] = useState<Installation[]>([])
  const [powerUnits, setPowerUnits] = useState<PowerUnit[]>([])
  const [devices, setDevices] = useState<Device[]>([])

  const [roomModal, setRoomModal] = useState(false)
  const [rackModal, setRackModal] = useState(false)
  const [installModal, setInstallModal] = useState(false)
  const [pduModal, setPduModal] = useState(false)
  const [connModal, setPduConnModal] = useState(false)
  const [editingRack, setEditingRack] = useState<Rack | null>(null)
  const [selectedPdu, setSelectedPdu] = useState<PowerUnit | null>(null)
  const [loading, setLoading] = useState(false)

  const [roomForm] = Form.useForm()
  const [rackForm] = Form.useForm()
  const [installForm] = Form.useForm()
  const [pduForm] = Form.useForm()
  const [connForm] = Form.useForm()
  const [startU, setStartU] = useState<number>(1)

  const loadHierarchy = useCallback(() => {
    racksApi.sites().then(setSites).catch((e) => message.error(apiErrorMessage(e)))
    racksApi.rooms().then(setRooms).catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadRacks = useCallback(() => {
    racksApi.list({ site_id: selectedSite, room_id: selectedRoom })
      .then(setRacks).catch((e) => message.error(apiErrorMessage(e)))
  }, [selectedSite, selectedRoom])

  const loadRackDetail = useCallback(() => {
    if (!rackView) return
    racksApi.get(rackView.rack.id).then(setRackView).catch(() => {})
    racksApi.installations(rackView.rack.id).then(setInstallations).catch(() => {})
    racksApi.powerUnits(rackView.rack.id).then(setPowerUnits).catch(() => {})
  }, [rackView?.rack.id]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { loadHierarchy(); loadRacks() }, [loadHierarchy, loadRacks])
  useEffect(() => { assetsApi.devices({ page: 1, page_size: 200 }).then((r) => setDevices(r.items)).catch(() => {}) }, [])
  useEffect(() => { if (rackView) loadRackDetail() }, [rackView?.rack.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const openRack = async (id: number) => {
    try { setRackView(await racksApi.get(id)) }
    catch (e) { message.error(apiErrorMessage(e)) }
  }

  // ---------- 机房 ----------
  const submitRoom = async () => {
    const values = await roomForm.validateFields()
    try {
      await racksApi.createRoom(values)
      message.success('机房已创建')
      setRoomModal(false); roomForm.resetFields(); loadHierarchy()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }
  const removeRoom = (room: Room) => Modal.confirm({
    title: `确认删除机房「${room.name}」？`, okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
    onOk: async () => { try { await racksApi.deleteRoom(room.id); message.success('已删除'); loadHierarchy(); loadRacks() } catch (e) { message.error(apiErrorMessage(e)) } },
  })

  // ---------- 机柜 ----------
  const openRackModal = (rack: Rack | null) => {
    setEditingRack(rack)
    if (rack) {
      rackForm.setFieldsValue({ name: rack.name, code: rack.code, total_u: rack.total_u, width_mm: rack.width_mm, depth_mm: rack.depth_mm, max_weight_kg: rack.max_weight_kg, notes: rack.notes })
    } else {
      rackForm.resetFields()
      rackForm.setFieldsValue({ room_id: selectedRoom ?? rooms[0]?.id, total_u: 42 })
    }
    setRackModal(true)
  }
  const submitRack = async () => {
    const values = await rackForm.validateFields()
    setLoading(true)
    try {
      if (editingRack) {
        await racksApi.update(editingRack.id, values)
        message.success('机柜已更新')
        if (rackView?.rack.id === editingRack.id) { const v = await racksApi.get(editingRack.id); setRackView(v) }
      } else {
        await racksApi.create(values)
        message.success('机柜已创建')
      }
      setRackModal(false); loadRacks()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setLoading(false) }
  }
  const removeRack = (rack: Rack) => {
    racksApi.deleteCheck(rack.id).then((check) => {
      if (!check.can_delete) {
        Modal.warning({ title: '无法删除机柜', content: <div><ul>{check.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></div>, okText: '知道了' })
        return
      }
      Modal.confirm({
        title: `确认删除机柜「${rack.name}」？`, okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
        onOk: async () => { await racksApi.remove(rack.id); message.success('机柜已删除'); if (rackView?.rack.id === rack.id) setRackView(null); loadRacks() },
      })
    })
  }

  // ---------- 上架 ----------
  const submitInstall = async () => {
    if (!rackView) return
    const values = await installForm.validateFields()
    try {
      await racksApi.install(rackView.rack.id, { ...values, rack_id: rackView.rack.id })
      message.success('设备上架成功')
      setInstallModal(false); installForm.resetFields(); loadRackDetail(); loadRacks()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }
  const uninstall = (inst: Installation) => {
    if (!rackView) return
    Modal.confirm({
      title: `确认将「${inst.device_name}」下架？`, okText: '下架', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => { await racksApi.uninstall(rackView.rack.id, inst.id); message.success('设备已下架'); loadRackDetail(); loadRacks() },
    })
  }

  // ---------- PDU ----------
  const submitPdu = async () => {
    if (!rackView) return
    const values = await pduForm.validateFields()
    try {
      await racksApi.createPowerUnit(rackView.rack.id, { ...values, rack_id: rackView.rack.id })
      message.success('PDU 已添加')
      setPduModal(false); pduForm.resetFields(); loadRackDetail()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }
  const submitConn = async () => {
    if (!rackView || !selectedPdu) return
    const values = await connForm.validateFields()
    try {
      await racksApi.addPowerConnection(rackView.rack.id, { ...values, power_unit_id: selectedPdu.id })
      message.success('供电连接已建立')
      setPduConnModal(false); connForm.resetFields(); loadRackDetail()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const rackColumns: ColumnsType<Rack> = [
    { title: '机柜', dataIndex: 'name', render: (v: string, r: Rack) => <a onClick={() => openRack(r.id)}>{v}</a> },
    { title: '所在机房', dataIndex: 'room_name', render: (v: string | null) => v ?? '-' },
    { title: '所属站点', dataIndex: 'site_name', render: (v: string | null) => v ?? '-' },
    { title: '容量', dataIndex: 'total_u', render: (v: number) => `${v}U` },
    {
      title: '使用率', dataIndex: 'utilization', width: 170,
      render: (v: number, r: Rack) => (
        <div>
          <Progress percent={v} size="small" strokeColor={v > 80 ? '#ff4d4f' : '#1668dc'} />
          <span style={{ fontSize: 11, color: '#888' }}>{r.installed_u} / {r.total_u}U · {r.device_count} 台</span>
        </div>
      ),
    },
    {
      title: '操作', key: 'action', width: 110,
      render: (_: unknown, r: Rack) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => openRackModal(r)}>编辑</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeRack(r)} />
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Row align="middle" justify="space-between" style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>机房机柜管理</Typography.Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => { loadHierarchy(); loadRacks() }}>刷新</Button>
          <Button icon={<ApartmentOutlined />} onClick={() => { roomForm.resetFields(); setRoomModal(true) }}>新建机房</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openRackModal(null)}>新建机柜</Button>
          <AiAssistant module="racks" />
        </Space>
      </Row>

      <Row gutter={16}>
        <Col span={6}>
          <Card title="站点 / 机房" size="small">
            <div style={{ marginBottom: 12 }}>
              <Select allowClear placeholder="全部站点" style={{ width: '100%' }} value={selectedSite}
                onChange={(v) => { setSelectedSite(v); setSelectedRoom(undefined) }}
                options={sites.map((s) => ({ value: s.id, label: `${s.name} (${s.rack_count} 机柜)` }))} />
            </div>
            <List size="small"
              dataSource={rooms.filter((r) => !selectedSite || r.site_id === selectedSite)}
              locale={{ emptyText: '暂无机房' }}
              renderItem={(room) => (
                <List.Item
                  className={selectedRoom === room.id ? 'selected-room' : ''}
                  style={{ cursor: 'pointer', background: selectedRoom === room.id ? '#e6f4ff' : undefined, borderRadius: 4, padding: '6px 8px' }}
                  onClick={() => setSelectedRoom(selectedRoom === room.id ? undefined : room.id)}
                  actions={[<Button key="d" type="link" size="small" danger onClick={(e) => { e.stopPropagation(); removeRoom(room) }}><DeleteOutlined /></Button>]}
                >
                  <List.Item.Meta
                    avatar={<DatabaseOutlined style={{ color: '#1668dc', marginTop: 4 }} />}
                    title={<span>{room.name} <Tag>{room.rack_count} 机柜</Tag></span>}
                    description={room.site_name ?? ''}
                  />
                </List.Item>
              )} />
          </Card>
        </Col>
        <Col span={18}>
          <Card title={<span>机柜列表 <Badge count={racks.length} showZero /></span>} size="small">
            <Table dataSource={racks} columns={rackColumns} rowKey="id" size="middle"
              pagination={false} locale={{ emptyText: '暂无机柜，点击「新建机柜」开始' }} />
          </Card>
        </Col>
      </Row>

      {/* 机柜详情抽屉 */}
      <Drawer title={rackView ? `机柜详情 - ${rackView.rack.name}` : '机柜详情'} open={!!rackView}
        onClose={() => setRackView(null)} width={900} destroyOnClose>
        {rackView && (
          <Tabs items={[
            {
              key: 'uview', label: 'U 位视图',
              children: (
                <div>
                  <Alert type="info" showIcon style={{ marginBottom: 12 }}
                    message={`${rackView.rack.total_u}U 机柜，已用 ${rackView.rack.installed_u}U，空闲 ${rackView.rack.free_u}U`} />
                  <div style={{ display: 'flex', gap: 16 }}>
                    <div style={{ width: 320, maxHeight: 560, overflowY: 'auto', border: '2px solid #434343', borderRadius: 6, padding: 4, background: '#fafafa' }}>
                      {[...rackView.units].sort((a, b) => b.position - a.position).map((unit) => (
                        <Tooltip key={unit.position} title={unit.device_name ? `${unit.device_name} (U${unit.position})` : `U${unit.position} 空闲`}>
                          <div
                            onClick={() => {
                              if (unit.device_id) {
                                const inst = installations.find((i) => i.id === unit.installation_id)
                                if (inst) Modal.confirm({
                                  title: `设备「${inst.device_name}」占用 U${inst.start_u}-${inst.start_u + inst.height_u - 1}`,
                                  content: `面板方向：${inst.face === 'front' ? '前' : '后'}`,
                                  okText: '下架', okButtonProps: { danger: true }, cancelText: '关闭',
                                  onOk: () => uninstall(inst),
                                })
                              } else {
                                setStartU(unit.position); installForm.setFieldsValue({ start_u: unit.position }); setInstallModal(true)
                              }
                            }}
                            style={{
                              height: 20, margin: '1px 0', display: 'flex', alignItems: 'center',
                              justifyContent: 'center', fontSize: 10, cursor: 'pointer',
                              background: unit.device_id ? (unit.front_occupied ? '#1668dc' : '#69c0ff') : '#fff',
                              color: unit.device_id ? '#fff' : '#bfbfbf',
                              border: '1px solid #d9d9d9', borderRadius: 2,
                            }}
                          >
                            U{unit.position}{unit.device_id ? ` ${unit.device_name?.slice(0, 10)}` : ''}
                          </div>
                        </Tooltip>
                      ))}
                    </div>
                    <div style={{ flex: 1 }}>
                      <Button type="primary" size="small" icon={<PlusOutlined />} style={{ marginBottom: 12 }}
                        onClick={() => { installForm.resetFields(); installForm.setFieldsValue({ start_u: startU, face: 'front', height_u: 1 }); setInstallModal(true) }}>
                        设备上架
                      </Button>
                      <List size="small" dataSource={installations} locale={{ emptyText: '暂无上架设备' }}
                        renderItem={(inst) => (
                          <List.Item actions={[<Button key="u" type="link" size="small" danger onClick={() => uninstall(inst)}>下架</Button>]}>
                            <List.Item.Meta
                              title={<span><Tag color="blue">U{inst.start_u}-{inst.start_u + inst.height_u - 1}</Tag>{inst.device_name}</span>}
                              description={`${inst.device_type ?? ''} · ${inst.device_ip ?? '无 IP'} · ${inst.face === 'front' ? '前面板' : '后面板'}`}
                            />
                          </List.Item>
                        )} />
                    </div>
                  </div>
                </div>
              ),
            },
            {
              key: 'power', label: `供电 PDU (${powerUnits.length})`,
              children: (
                <div>
                  <Button type="primary" size="small" icon={<PlusOutlined />} style={{ marginBottom: 12 }}
                    onClick={() => { pduForm.resetFields(); pduForm.setFieldsValue({ feed: 'A' }); setPduModal(true) }}>添加 PDU</Button>
                  {powerUnits.length ? powerUnits.map((pdu) => (
                    <Card key={pdu.id} size="small" title={<span>{pdu.name} <Tag color="purple">PDU {pdu.feed}</Tag></span>}
                      extra={<Button type="link" size="small" onClick={() => { setSelectedPdu(pdu); connForm.resetFields(); setPduConnModal(true) }}>设备接电</Button>}
                      style={{ marginBottom: 12 }}>
                      <Descriptions size="small" column={3}>
                        <Descriptions.Item label="额定功率">{pdu.rated_watts ? `${pdu.rated_watts}W` : '-'}</Descriptions.Item>
                        <Descriptions.Item label="安装位置">{pdu.position_u ? `U${pdu.position_u}` : '-'}</Descriptions.Item>
                        <Descriptions.Item label="已接设备">{pdu.connections.length}</Descriptions.Item>
                      </Descriptions>
                      {pdu.connections.length > 0 && (
                        <div style={{ marginTop: 8 }}>
                          {pdu.connections.map((conn) => (
                            <Tag key={conn.id} color="cyan" style={{ marginBottom: 4 }}>
                              {conn.device_name ?? conn.device_id} {conn.port_no ? `· ${conn.port_no}` : ''}
                            </Tag>
                          ))}
                        </div>
                      )}
                    </Card>
                  )) : <Empty description="暂无 PDU" />}
                </div>
              ),
            },
            {
              key: 'info', label: '机柜信息',
              children: (
                <Descriptions bordered column={2} size="small">
                  <Descriptions.Item label="机柜名称" span={2}>{rackView.rack.name}</Descriptions.Item>
                  <Descriptions.Item label="编号">{rackView.rack.code ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="容量">{rackView.rack.total_u}U</Descriptions.Item>
                  <Descriptions.Item label="宽度">{rackView.rack.width_mm ? `${rackView.rack.width_mm}mm` : '-'}</Descriptions.Item>
                  <Descriptions.Item label="深度">{rackView.rack.depth_mm ? `${rackView.rack.depth_mm}mm` : '-'}</Descriptions.Item>
                  <Descriptions.Item label="最大承重">{rackView.rack.max_weight_kg ? `${rackView.rack.max_weight_kg}kg` : '-'}</Descriptions.Item>
                  <Descriptions.Item label="使用率">{rackView.rack.utilization}%</Descriptions.Item>
                  <Descriptions.Item label="备注" span={2}>{rackView.rack.notes ?? '-'}</Descriptions.Item>
                </Descriptions>
              ),
            },
          ]} />
        )}
      </Drawer>

      {/* 机房表单 */}
      <Modal title="新建机房" open={roomModal} onCancel={() => setRoomModal(false)} onOk={submitRoom} okText="创建" cancelText="取消">
        <Form form={roomForm} layout="vertical">
          <Form.Item name="site_id" label="所属站点" rules={[{ required: true }]}>
            <SiteSelect sites={sites} allowClear={false} />
          </Form.Item>
          <Form.Item name="name" label="机房名称" rules={[{ required: true }]}><Input placeholder="例如：A栋核心机房" /></Form.Item>
          <Form.Item name="code" label="机房编号"><Input placeholder="例如：A-101" /></Form.Item>
          <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 机柜表单 */}
      <Modal title={editingRack ? '编辑机柜' : '新建机柜'} open={rackModal} onCancel={() => setRackModal(false)} onOk={submitRack} confirmLoading={loading} okText="保存" cancelText="取消">
        <Form form={rackForm} layout="vertical" initialValues={{ total_u: 42 }}>
          {!editingRack && <Form.Item name="room_id" label="所属机房" rules={[{ required: true }]}>
            <Select options={rooms.map((r) => ({ value: r.id, label: `${r.site_name ?? ''} / ${r.name}` }))} />
          </Form.Item>}
          <Row gutter={16}>
            <Col span={12}><Form.Item name="name" label="机柜名称" rules={[{ required: true }]}><Input placeholder="例如：A01机柜" /></Form.Item></Col>
            <Col span={12}><Form.Item name="code" label="机柜编号"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="total_u" label="容量 (U)" rules={[{ required: true }]}><InputNumber min={1} max={100} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={12}><Form.Item name="max_weight_kg" label="最大承重 (kg)"><InputNumber min={0} style={{ width: '100%' }} /></Form.Item></Col>
          </Row>
          <Form.Item name="notes" label="备注"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 上架表单 */}
      <Modal title="设备上架" open={installModal} onCancel={() => setInstallModal(false)} onOk={submitInstall} okText="上架" cancelText="取消">
        <Form form={installForm} layout="vertical" initialValues={{ face: 'front', height_u: 1 }}>
          <Form.Item name="device_id" label="设备" rules={[{ required: true }]}>
            <Select showSearch optionFilterProp="label"
              options={devices.filter((d) => !d.rack_id).map((d) => ({ value: d.id, label: `${d.name} (${d.device_type})` }))} />
          </Form.Item>
          <Row gutter={16}>
            <Col span={8}><Form.Item name="start_u" label="起始 U 位" rules={[{ required: true }]}><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="height_u" label="占用 U 数" rules={[{ required: true }]}><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="face" label="面板方向">
              <Select options={[{ value: 'front', label: '前面板' }, { value: 'rear', label: '后面板' }]} />
            </Form.Item></Col>
          </Row>
        </Form>
      </Modal>

      {/* PDU 表单 */}
      <Modal title="添加 PDU" open={pduModal} onCancel={() => setPduModal(false)} onOk={submitPdu} okText="添加" cancelText="取消">
        <Form form={pduForm} layout="vertical" initialValues={{ feed: 'A' }}>
          <Form.Item name="name" label="PDU 名称" rules={[{ required: true }]}><Input placeholder="例如：PDU-A" /></Form.Item>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="feed" label="供电相位">
              <Select options={[{ value: 'A', label: 'A 路' }, { value: 'B', label: 'B 路' }]} />
            </Form.Item></Col>
            <Col span={12}><Form.Item name="position_u" label="安装 U 位"><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
          </Row>
          <Form.Item name="rated_watts" label="额定功率 (W)"><InputNumber min={0} style={{ width: '100%' }} /></Form.Item>
        </Form>
      </Modal>

      {/* 供电连接表单 */}
      <Modal title="设备接入 PDU" open={connModal} onCancel={() => setPduConnModal(false)} onOk={submitConn} okText="连接" cancelText="取消">
        <Form form={connForm} layout="vertical" initialValues={{ feed: 'A' }}>
          <Form.Item name="device_id" label="设备" rules={[{ required: true }]}>
            <Select showSearch optionFilterProp="label" options={devices.map((d) => ({ value: d.id, label: d.name }))} />
          </Form.Item>
          <Form.Item name="port_no" label="PDU 插口编号"><Input placeholder="例如：PORT-05" /></Form.Item>
          <Form.Item name="feed" label="供电相位">
            <Select options={[{ value: 'A', label: 'A 路' }, { value: 'B', label: 'B 路' }]} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
