import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Badge, Button, Card, Col, Descriptions, Empty, Form, Input, InputNumber,
  List, message, Modal, Progress, Row, Select, Space, Statistic, Switch, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import {
  PlusOutlined, DeleteOutlined, ThunderboltOutlined, ReloadOutlined,
  WarningOutlined, CheckCircleOutlined, EditOutlined, DownloadOutlined, UploadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { ipamApi } from '@/api/ipam'
import { apiErrorMessage, tokenStore } from '@/api/client'
import { assetsApi } from '@/api/assets'
import { interfacesApi } from '@/api/interfaces'
import type { IpAddress, IpamStats, Prefix, PrefixDetail, Vlan, Vrf, AllocationHints } from '@/types/ipam'
import { IP_STATUS, ONLINE_STATUS } from '@/types/ipam'
import type { Device, DeviceInterface, Site } from '@/types/assets'
import AiAssistant from '@/components/AiAssistant'
import SiteSelect from '@/components/SiteSelect'
import ArpProbePanel from './ArpProbePanel'
import AddressImportDrawer from './AddressImportDrawer'

export default function Ipam() {
  const [activeTab, setActiveTab] = useState('prefixes')
  const [prefixes, setPrefixes] = useState<Prefix[]>([])
  const [addresses, setAddresses] = useState<IpAddress[]>([])
  const [addressTotal, setAddressTotal] = useState(0)
  const [addrPage, setAddrPage] = useState(1)
  const [vlans, setVlans] = useState<Vlan[]>([])
  const [vrfs, setVrf] = useState<Vrf[]>([])
  const [sites, setSites] = useState<Site[]>([])
  const [devices, setDevices] = useState<Device[]>([])
  const [stats, setStats] = useState<IpamStats | null>(null)
  const [allocateHints, setAllocateHints] = useState<AllocationHints | null>(null)
  const [conflicts, setConflicts] = useState<{ total: number; conflicts: Array<{ id: string; type: string; severity: string; message: string }> } | null>(null)
  const [prefixFilter, setPrefixFilter] = useState<number | undefined>()
  const [statusFilter, setStatusFilter] = useState<string | undefined>()
  const [addrSearchText, setAddrSearchText] = useState('')
  const [addrKeyword, setAddrKeyword] = useState('')

  const [prefixModal, setPrefixModal] = useState(false)
  const [prefixDetail, setPrefixDetail] = useState<PrefixDetail | null>(null)
  const [allocateModal, setAllocateModal] = useState(false)
  const [vlanModal, setVlanModal] = useState(false)
  const [vrfModal, setVrfModal] = useState(false)
  const [addrModal, setAddrModal] = useState(false)
  const [editingAddr, setEditingAddr] = useState<IpAddress | null>(null)
  const [addrInterfaces, setAddrInterfaces] = useState<DeviceInterface[]>([])
  const [importOpen, setImportOpen] = useState(false)
  const [loading, setLoading] = useState(false)

  const [prefixForm] = Form.useForm()
  const [allocateForm] = Form.useForm()
  const [vlanForm] = Form.useForm()
  const [vrfForm] = Form.useForm()
  const [addrForm] = Form.useForm()
  const addrDeviceId = Form.useWatch<number | undefined>('device_id', addrForm)

  const loadPrefixes = useCallback(() => {
    ipamApi.prefixes().then(setPrefixes).catch((e) => message.error(apiErrorMessage(e)))
  }, [])
  const loadAddresses = useCallback(() => {
    ipamApi.addresses({
      page: addrPage, page_size: 50, prefix_id: prefixFilter, status: statusFilter,
      keyword: addrKeyword || undefined,
    })
      .then((r) => { setAddresses(r.items); setAddressTotal(r.total) })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [addrPage, prefixFilter, statusFilter, addrKeyword])
  const loadVlans = useCallback(() => {
    ipamApi.vlans().then(setVlans).catch((e) => message.error(apiErrorMessage(e)))
  }, [])
  const loadVrfs = useCallback(() => {
    ipamApi.vrfs().then(setVrf).catch((e) => message.error(apiErrorMessage(e)))
  }, [])
  const loadStats = useCallback(() => {
    ipamApi.stats().then(setStats).catch((e) => message.error(apiErrorMessage(e)))
    ipamApi.conflicts().then(setConflicts).catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadAll = useCallback(() => {
    loadPrefixes(); loadAddresses(); loadVlans(); loadVrfs(); loadStats()
  }, [loadPrefixes, loadAddresses, loadVlans, loadVrfs, loadStats])

  const loadAddrInterfaces = useCallback((deviceId?: number | null) => {
    if (!deviceId) {
      setAddrInterfaces([])
      return
    }
    interfacesApi.list(deviceId)
      .then((r) => setAddrInterfaces(r.items))
      .catch(() => setAddrInterfaces([]))
  }, [])

  useEffect(() => { loadAll() }, [loadAll])
  useEffect(() => {
    assetsApi.sites().then(setSites).catch(() => {})
    assetsApi.devices({ page: 1, page_size: 200 }).then((r) => setDevices(r.items)).catch(() => {})
  }, [])

  // ---------- 网段操作 ----------
  const submitPrefix = async () => {
    const values = await prefixForm.validateFields()
    setLoading(true)
    try {
      // 先做重叠预检
      const check = await ipamApi.checkOverlap(values.cidr)
      if (check.overlaps) {
        const names = check.conflicting_prefixes.map((p) => p.cidr).join('、')
        message.error(`网段与现有网段重叠：${names}`)
        return
      }
      await ipamApi.createPrefix(values)
      message.success('网段已创建')
      setPrefixModal(false)
      prefixForm.resetFields()
      loadAll()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setLoading(false) }
  }

  const showPrefixDetail = async (id: number) => {
    try { setPrefixDetail(await ipamApi.prefixDetail(id)) }
    catch (e) { message.error(apiErrorMessage(e)) }
  }

  const removePrefix = (prefix: Prefix) => {
    Modal.confirm({
      title: `确认删除网段「${prefix.cidr}」？`,
      content: '网段下如有 IP 地址记录则需先清理。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try { await ipamApi.deletePrefix(prefix.id); message.success('网段已删除'); loadAll() }
        catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  // ---------- IP 地址操作 ----------
  /** 打开自动分配弹窗，并按所选网段加载 ARP 探测的占用提示。 */
  const openAllocate = async (prefixId?: number) => {
    setAllocateModal(true)
    try {
      setAllocateHints(await ipamApi.allocationHints(prefixId))
    } catch {
      setAllocateHints(null)
    }
  }

  const submitAllocate = async () => {
    const values = await allocateForm.validateFields()
    setLoading(true)
    try {
      const result = await ipamApi.autoAllocate(values)
      message.success(`已分配 ${result.allocated} 个 IP：${result.addresses.map((a) => a.address).join(', ')}`)
      setAllocateModal(false)
      allocateForm.resetFields()
      loadAll()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setLoading(false) }
  }

  const openCreateAddress = () => {
    setEditingAddr(null)
    setAddrInterfaces([])
    addrForm.resetFields()
    addrForm.setFieldsValue({ status: 'allocated' })
    setAddrModal(true)
  }

  const openEditAddress = (addr: IpAddress) => {
    setEditingAddr(addr)
    addrForm.resetFields()
    addrForm.setFieldsValue({
      address: addr.address,
      prefix_id: addr.prefix_id ?? undefined,
      status: addr.status,
      site_id: addr.site_id ?? undefined,
      device_id: addr.device_id ?? undefined,
      interface_id: addr.interface_id ?? undefined,
      vlan_id: addr.vlan_id ?? undefined,
      vrf_id: addr.vrf_id ?? undefined,
      purpose: addr.purpose ?? '',
      notes: addr.notes ?? '',
    })
    loadAddrInterfaces(addr.device_id)
    setAddrModal(true)
  }

  const submitAddress = async () => {
    const values = await addrForm.validateFields()
    setLoading(true)
    try {
      const textOrNull = (value: unknown) => {
        const text = String(value ?? '').trim()
        return text || null
      }
      const payload = {
        address: values.address,
        prefix_id: values.prefix_id ?? null,
        status: values.status,
        site_id: values.site_id ?? null,
        device_id: values.device_id ?? null,
        interface_id: values.interface_id ?? null,
        vlan_id: values.vlan_id ?? null,
        vrf_id: values.vrf_id ?? null,
        purpose: textOrNull(values.purpose),
        notes: textOrNull(values.notes),
      }
      if (editingAddr) {
        await ipamApi.updateAddress(editingAddr.id, payload)
        message.success('IP 地址归属已更新')
      } else {
        await ipamApi.createAddress(payload)
        message.success('IP 地址已分配')
      }
      setAddrModal(false)
      setEditingAddr(null)
      addrForm.resetFields()
      loadAll()
    } catch (e) { message.error(apiErrorMessage(e)) }
    finally { setLoading(false) }
  }

  const exportAddresses = () => {
    const token = tokenStore.get()
    const params = new URLSearchParams()
    if (prefixFilter) params.set('prefix_id', String(prefixFilter))
    if (statusFilter) params.set('status', statusFilter)
    if (addrKeyword) params.set('keyword', addrKeyword)
    const query = params.toString()
    fetch(`/api/v1${ipamApi.addressesExportUrl}${query ? `?${query}` : ''}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then(async (resp) => {
        if (!resp.ok) {
          const body = await resp.json().catch(() => null)
          throw new Error(body?.message ?? `导出失败：HTTP ${resp.status}`)
        }
        return resp.blob()
      })
      .then((blob) => {
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = 'ipam_addresses.csv'
        a.click()
        URL.revokeObjectURL(url)
        message.success('IP 地址列表已导出')
      })
      .catch((e) => message.error(e instanceof Error ? e.message : apiErrorMessage(e)))
  }

  const release = (addr: IpAddress) => {
    Modal.confirm({
      title: `确认释放 IP「${addr.address}」？`,
      content: '释放后状态变为"未分配"，设备与接口关联将被清除。',
      okText: '释放', cancelText: '取消',
      onOk: async () => {
        try { await ipamApi.releaseAddress(addr.id); message.success('IP 已释放'); loadAll() }
        catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  const removeAddress = (addr: IpAddress) => {
    Modal.confirm({
      title: `确认删除 IP 记录「${addr.address}」？`,
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try { await ipamApi.deleteAddress(addr.id); message.success('IP 记录已删除'); loadAll() }
        catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  // ---------- VLAN / VRF ----------
  const submitVlan = async () => {
    const values = await vlanForm.validateFields()
    try { await ipamApi.createVlan(values); message.success('VLAN 已创建'); setVlanModal(false); vlanForm.resetFields(); loadVlans(); loadStats() }
    catch (e) { message.error(apiErrorMessage(e)) }
  }
  const submitVrf = async () => {
    const values = await vrfForm.validateFields()
    try { await ipamApi.createVrf(values); message.success('VRF 已创建'); setVrfModal(false); vrfForm.resetFields(); loadVrfs(); loadStats() }
    catch (e) { message.error(apiErrorMessage(e)) }
  }
  const removeVlan = (id: number) => Modal.confirm({
    title: '确认删除 VLAN？', okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
    onOk: async () => { try { await ipamApi.deleteVlan(id); message.success('已删除'); loadVlans(); loadStats() } catch (e) { message.error(apiErrorMessage(e)) } },
  })
  const removeVrf = (id: number) => Modal.confirm({
    title: '确认删除 VRF？', okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
    onOk: async () => { try { await ipamApi.deleteVrf(id); message.success('已删除'); loadVrfs(); loadStats() } catch (e) { message.error(apiErrorMessage(e)) } },
  })

  const prefixColumns: ColumnsType<Prefix> = [
    { title: 'CIDR', dataIndex: 'cidr', render: (v: string, r: Prefix) => <a onClick={() => showPrefixDetail(r.id)}>{v}</a> },
    { title: '版本', dataIndex: 'version', width: 70, render: (v: number) => <Tag color={v === 4 ? 'blue' : 'purple'}>IPv{v}</Tag> },
    { title: '网关', dataIndex: 'gateway', render: (v: string | null) => v ?? '-' },
    { title: 'VLAN', dataIndex: 'vlan_id', render: (v: number | null) => v ? vlans.find((x) => x.id === v)?.name ?? v : '-' },
    { title: 'VRF', dataIndex: 'vrf_id', render: (v: number | null) => v ? vrfs.find((x) => x.id === v)?.name ?? v : '-' },
    {
      title: '使用率', dataIndex: 'utilization', width: 160,
      render: (v: number, r: Prefix) => (
        <div>
          <Progress percent={v} size="small" strokeColor={v > 80 ? '#ff4d4f' : '#1668dc'} />
          <span style={{ fontSize: 11, color: '#888' }}>{r.used_addresses} / {r.total_addresses}</span>
        </div>
      ),
    },
    {
      title: '操作', key: 'action', width: 130,
      render: (_: unknown, r: Prefix) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<ThunderboltOutlined />} onClick={() => { allocateForm.setFieldsValue({ prefix_id: r.id, count: 1, status: 'allocated', skip_occupied: true }); void openAllocate(r.id) }}>分配</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removePrefix(r)} />
        </Space>
      ),
    },
  ]

  const addressColumns: ColumnsType<IpAddress> = [
    { title: 'IP 地址', dataIndex: 'address', render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span> },
    { title: '状态', dataIndex: 'status', render: (v: string) => <Tag color={IP_STATUS[v]?.color ?? 'default'}>{IP_STATUS[v]?.label ?? v}</Tag> },
    {
      title: '在线状况', dataIndex: 'online_status', width: 110,
      render: (v: string, r: IpAddress) => (
        <Tooltip title={r.last_probe_at ? `最近探测：${new Date(r.last_probe_at).toLocaleString('zh-CN')}${r.last_probe_mac ? ` · MAC ${r.last_probe_mac}` : ''}` : '尚未执行 ARP 探测'}>
          <Tag color={ONLINE_STATUS[v]?.color ?? 'default'}>{ONLINE_STATUS[v]?.label ?? v}</Tag>
        </Tooltip>
      ),
    },
    { title: '所属网段', dataIndex: 'prefix_cidr', render: (v: string | null) => v ?? '-' },
    {
      title: '站点', dataIndex: 'site_id',
      render: (v: number | null) => v ? (sites.find((s) => s.id === v)?.name ?? v) : '-',
    },
    {
      title: '归属设备 / 接口', key: 'owner',
      render: (_: unknown, r: IpAddress) => (r.device_name || r.interface_name)
        ? (
          <div>
            <div>{r.device_name ?? '-'}</div>
            {r.interface_name && <div style={{ fontSize: 11, color: '#888' }}>{r.interface_name}</div>}
          </div>
        )
        : '-',
    },
    { title: '用途', dataIndex: 'purpose', render: (v: string | null) => v ?? '-' },
    {
      title: '操作', key: 'action', width: 190,
      render: (_: unknown, r: IpAddress) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openEditAddress(r)}>编辑</Button>
          {r.status !== 'available' && <Button type="link" size="small" onClick={() => release(r)}>释放</Button>}
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeAddress(r)} />
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Row align="middle" justify="space-between" style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>IP 地址管理</Typography.Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={loadAll}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setPrefixModal(true)}>新建网段</Button>
          <AiAssistant module="ipam" />
        </Space>
      </Row>

      {conflicts && conflicts.total > 0 && (
        <Alert
          type="warning"
          showIcon
          icon={<WarningOutlined />}
          style={{ marginBottom: 16 }}
          message={`检测到 ${conflicts.total} 项冲突（网段重叠 ${conflicts.conflicts.filter((c) => c.type === 'prefix_overlap').length}，重复分配 ${conflicts.conflicts.filter((c) => c.type === 'duplicate_assignment').length}）`}
        />
      )}

      <Tabs activeKey={activeTab} onChange={setActiveTab} items={[
        {
          key: 'prefixes', label: `网段管理 (${prefixes.length})`,
          children: (
            <Card>
              <Table dataSource={prefixes} columns={prefixColumns} rowKey="id" size="middle"
                pagination={false} locale={{ emptyText: '暂无网段，点击「新建网段」开始' }} />
            </Card>
          ),
        },
        {
          key: 'addresses', label: `IP 地址 (${addressTotal})`,
          children: (
            <Card>
              <Space style={{ marginBottom: 12 }} wrap>
                <Select allowClear placeholder="按网段筛选" style={{ width: 200 }}
                  value={prefixFilter} onChange={(v) => { setPrefixFilter(v); setAddrPage(1) }}
                  options={prefixes.map((p) => ({ value: p.id, label: p.cidr }))} />
                <Select allowClear placeholder="按状态筛选" style={{ width: 140 }}
                  value={statusFilter} onChange={(v) => { setStatusFilter(v); setAddrPage(1) }}
                  options={Object.entries(IP_STATUS).map(([value, meta]) => ({ value, label: meta.label }))} />
                <Input.Search
                  allowClear
                  placeholder="按 IP 地址或用途查询"
                  style={{ width: 240 }}
                  value={addrSearchText}
                  onChange={(e) => {
                    const value = e.target.value
                    setAddrSearchText(value)
                    if (!value.trim() && addrKeyword) {
                      setAddrKeyword('')
                      setAddrPage(1)
                    }
                  }}
                  onSearch={(value) => {
                    setAddrKeyword(value.trim())
                    setAddrPage(1)
                  }}
                />
                <Button icon={<ThunderboltOutlined />} onClick={() => { allocateForm.resetFields(); allocateForm.setFieldsValue({ count: 1, status: 'allocated', skip_occupied: true }); void openAllocate() }}>自动分配</Button>
                <Button icon={<PlusOutlined />} onClick={openCreateAddress}>手动添加</Button>
                <Button icon={<DownloadOutlined />} onClick={exportAddresses}>导出 CSV</Button>
                <Button icon={<UploadOutlined />} onClick={() => setImportOpen(true)}>批量导入</Button>
              </Space>
              <Table dataSource={addresses} columns={addressColumns} rowKey="id" size="middle"
                pagination={{ current: addrPage, total: addressTotal, pageSize: 50, onChange: setAddrPage, showTotal: (t) => `共 ${t} 个地址` }}
                locale={{ emptyText: (addrKeyword || prefixFilter || statusFilter) ? '没有匹配的 IP 地址记录' : '暂无 IP 地址记录' }} />
            </Card>
          ),
        },
        {
          key: 'probe', label: 'ARP 在线探测',
          children: <ArpProbePanel onProbed={loadAll} />,
        },
        {
          key: 'vlans', label: 'VLAN / VRF',
          children: (
            <Row gutter={16}>
              <Col span={12}>
                <Card title={<span>VLAN <Button size="small" type="link" onClick={() => setVlanModal(true)}>新建</Button></span>} size="small">
                  <List dataSource={vlans} locale={{ emptyText: '暂无 VLAN' }}
                    renderItem={(v) => (
                      <List.Item actions={[<Button key="d" type="link" size="small" danger onClick={() => removeVlan(v.id)}>删除</Button>]}>
                        <List.Item.Meta title={<span>VLAN {v.vlan_id} - {v.name}</span>} description={v.description ?? '无描述'} />
                      </List.Item>
                    )} />
                </Card>
              </Col>
              <Col span={12}>
                <Card title={<span>VRF <Button size="small" type="link" onClick={() => setVrfModal(true)}>新建</Button></span>} size="small">
                  <List dataSource={vrfs} locale={{ emptyText: '暂无 VRF' }}
                    renderItem={(v) => (
                      <List.Item actions={[<Button key="d" type="link" size="small" danger onClick={() => removeVrf(v.id)}>删除</Button>]}>
                        <List.Item.Meta title={<span>{v.name} <Tag>{v.rd ?? '-'}</Tag></span>} description={v.description ?? '无描述'} />
                      </List.Item>
                    )} />
                </Card>
              </Col>
            </Row>
          ),
        },
        {
          key: 'stats', label: '统计与冲突',
          children: stats ? (
            <div>
              <Row gutter={[16, 16]}>
                <Col span={6}><Card><Statistic title="网段总数" value={stats.prefixes_total} suffix={`个 (IPv4 ${stats.ipv4_prefixes} / IPv6 ${stats.ipv6_prefixes})`} /></Card></Col>
                <Col span={6}><Card><Statistic title="IP 地址记录" value={stats.addresses_total} suffix="个" /></Card></Col>
                <Col span={6}><Card><Statistic title="VLAN 数量" value={stats.vlans_total} suffix="个" /></Card></Col>
                <Col span={6}><Card><Statistic title="VRF 数量" value={stats.vrfs_total} suffix="个" /></Card></Col>
              </Row>
              <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
                <Col span={12}>
                  <Card title="整体使用率">
                    <Progress percent={stats.overall_utilization} strokeColor={stats.overall_utilization > 80 ? '#ff4d4f' : '#1668dc'} />
                    <div style={{ marginTop: 16 }}>
                      {Object.entries(stats.addresses_by_status).map(([status, count]) => (
                        <Tag key={status} color={IP_STATUS[status]?.color ?? 'default'} style={{ marginBottom: 4 }}>
                          {IP_STATUS[status]?.label ?? status}: {count}
                        </Tag>
                      ))}
                    </div>
                  </Card>
                </Col>
                <Col span={12}>
                  <Card title="使用率最高的网段">
                    <List dataSource={stats.top_prefixes} locale={{ emptyText: '暂无网段' }}
                      renderItem={(p) => (
                        <List.Item>
                          <List.Item.Meta title={p.cidr} description={`${p.used_addresses} / ${p.total_addresses}`} />
                          <Progress percent={p.utilization} size="small" style={{ width: 120 }} />
                        </List.Item>
                      )} />
                  </Card>
                </Col>
              </Row>
              <Card title="冲突检测报告" style={{ marginTop: 16 }} extra={<Badge count={conflicts?.total ?? 0} showZero />}>
                {conflicts && conflicts.conflicts.length ? (
                  <List dataSource={conflicts.conflicts}
                    renderItem={(c) => (
                      <List.Item>
                        <List.Item.Meta
                          title={<span><Tag color={c.severity === 'error' ? 'red' : 'orange'}>{c.type}</Tag>{c.message}</span>}
                        />
                      </List.Item>
                    )} />
                ) : <Empty description={<span><CheckCircleOutlined /> 未检测到冲突</span>} image={Empty.PRESENTED_IMAGE_SIMPLE} />}
              </Card>
            </div>
          ) : <Card loading />,
        },
      ]} />

      {/* 新建网段 */}
      <Modal title="新建网段" open={prefixModal} onCancel={() => setPrefixModal(false)} onOk={submitPrefix} confirmLoading={loading} okText="创建" cancelText="取消" width={560}>
        <Form form={prefixForm} layout="vertical" initialValues={{ site_id: 1 }}>
          <Form.Item name="cidr" label="CIDR 网段" rules={[{ required: true, message: '请输入 CIDR，如 192.168.1.0/24' }]}>
            <Input placeholder="例如：192.168.20.0/24 或 2001:db8::/64" />
          </Form.Item>
          <Form.Item name="gateway" label="网关"><Input placeholder="例如：192.168.20.1" /></Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="site_id" label="所属站点"><SiteSelect sites={sites} /></Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="vlan_id" label="VLAN"><Select allowClear options={vlans.map((v) => ({ value: v.id, label: `VLAN ${v.vlan_id} - ${v.name}` }))} /></Form.Item>
            </Col>
          </Row>
          <Form.Item name="vrf_id" label="VRF"><Select allowClear options={vrfs.map((v) => ({ value: v.id, label: v.name }))} /></Form.Item>
          <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 网段详情 */}
      <Modal title="网段详情" open={!!prefixDetail} onCancel={() => setPrefixDetail(null)} footer={null} width={560}>
        {prefixDetail && (
          <Descriptions bordered column={2} size="small">
            <Descriptions.Item label="CIDR" span={2}>{prefixDetail.prefix.cidr}</Descriptions.Item>
            <Descriptions.Item label="网络地址">{prefixDetail.network}</Descriptions.Item>
            <Descriptions.Item label="子网掩码">{prefixDetail.netmask}</Descriptions.Item>
            <Descriptions.Item label="广播地址">{prefixDetail.broadcast ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="网关">{prefixDetail.gateway ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="首个可用 IP">{prefixDetail.first_usable ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="最后可用 IP">{prefixDetail.last_usable ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="地址总数">{prefixDetail.total_addresses}</Descriptions.Item>
            <Descriptions.Item label="可用地址数">{prefixDetail.usable_addresses}</Descriptions.Item>
            <Descriptions.Item label="已使用">{prefixDetail.prefix.used_addresses}</Descriptions.Item>
            <Descriptions.Item label="使用率">{prefixDetail.prefix.utilization}%</Descriptions.Item>
          </Descriptions>
        )}
      </Modal>

      {/* 自动分配 */}
      <Modal title="从网段自动分配 IP" open={allocateModal} onCancel={() => setAllocateModal(false)} onOk={submitAllocate} confirmLoading={loading} okText="分配" cancelText="取消">
        <Form form={allocateForm} layout="vertical" initialValues={{ count: 1, status: 'allocated', skip_occupied: true }}>
          <Form.Item name="prefix_id" label="目标网段" rules={[{ required: true, message: '请选择网段' }]}>
            <Select options={prefixes.map((p) => ({ value: p.id, label: `${p.cidr} (已用 ${p.used_addresses}/${p.total_addresses})` }))} />
          </Form.Item>
          <Form.Item name="count" label="分配数量" rules={[{ required: true }]}><InputNumber min={1} max={100} style={{ width: '100%' }} /></Form.Item>
          <Form.Item name="status" label="分配状态">
            <Select options={[
              { value: 'allocated', label: '已分配' }, { value: 'reserved', label: '已预留' },
              { value: 'used', label: '已使用' },
            ]} />
          </Form.Item>
          <Form.Item name="purpose" label="用途"><Input placeholder="例如：服务器管理口" /></Form.Item>
          <Form.Item
            name="skip_occupied"
            label="避开 ARP 探测到的占用地址"
            valuePropName="checked"
            extra="自动分配时跳过「在线但台账未登记」的地址，避免把实际已被占用的 IP 分配出去"
          >
            <Switch checkedChildren="避开" unCheckedChildren="不避" />
          </Form.Item>
        </Form>
        <div style={{ fontSize: 12, color: '#888', marginBottom: allocateHints?.occupied_but_available.length ? 12 : 0 }}>
          自动分配会跳过显式网关、按掩码计算的网关候选地址（如 /24 的 .1、.254）及广播地址（如 .255）。
        </div>
        {allocateHints && allocateHints.occupied_but_available.length > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={`该网段有 ${allocateHints.occupied_but_available.length} 个地址 ARP 探测为在线，但台账仍显示未分配`}
            description={
              <Space direction="vertical" size={2}>
                {allocateHints.occupied_but_available.slice(0, 10).map((item) => (
                  <span key={item.id} style={{ fontFamily: 'monospace' }}>
                    {item.address}{item.mac ? `（${item.mac}）` : ''}
                  </span>
                ))}
                {allocateHints.occupied_but_available.length > 10 && (
                  <span>…… 其余 {allocateHints.occupied_but_available.length - 10} 个</span>
                )}
              </Space>
            }
          />
        )}
      </Modal>

      {/* 手动添加 IP */}
      <Modal
        title={editingAddr ? `编辑 IP 地址「${editingAddr.address}」` : '手动分配 IP 地址'}
        open={addrModal}
        onCancel={() => { setAddrModal(false); setEditingAddr(null) }}
        onOk={submitAddress}
        confirmLoading={loading}
        okText={editingAddr ? '保存' : '分配'}
        cancelText="取消"
        width={680}
      >
        <Form form={addrForm} layout="vertical" initialValues={{ status: 'allocated' }}>
          <Form.Item name="address" label="IP 地址" rules={[{ required: true, message: '请输入 IP 地址' }]}>
            <Input placeholder="例如：192.168.10.50" />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="prefix_id" label="所属网段">
                <Select allowClear options={prefixes.map((p) => ({ value: p.id, label: p.cidr }))} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="status" label="状态">
                <Select options={Object.entries(IP_STATUS).map(([value, meta]) => ({ value, label: meta.label }))} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="site_id" label="所属站点">
                <SiteSelect sites={sites} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="vlan_id" label="VLAN">
                <Select allowClear options={vlans.map((v) => ({ value: v.id, label: `VLAN ${v.vlan_id} - ${v.name}` }))} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="vrf_id" label="VRF">
            <Select allowClear options={vrfs.map((v) => ({ value: v.id, label: v.name }))} />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="device_id" label="关联设备">
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  style={{ width: '100%' }}
                  options={devices.map((d) => ({ value: d.id, label: `${d.name} (${d.management_ip ?? '无 IP'})` }))}
                  placeholder="暂不关联"
                  onChange={(v) => {
                    addrForm.setFieldValue('interface_id', undefined)
                    loadAddrInterfaces(v)
                  }}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="interface_id" label="关联接口">
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  style={{ width: '100%' }}
                  disabled={!addrDeviceId}
                  options={addrInterfaces.map((i) => ({
                    value: i.id,
                    label: `${i.name}${i.ip_address ? ` · ${i.ip_address}` : ''}`,
                  }))}
                  placeholder={addrDeviceId ? '选择接口（可选）' : '请先选择关联设备'}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="purpose" label="用途"><Input placeholder="例如：服务器管理口 / 办公区 AP" /></Form.Item>
          <Form.Item name="notes" label="备注"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 新建 VLAN */}
      <Modal title="新建 VLAN" open={vlanModal} onCancel={() => setVlanModal(false)} onOk={submitVlan} okText="创建" cancelText="取消">
        <Form form={vlanForm} layout="vertical">
          <Form.Item name="vlan_id" label="VLAN ID" rules={[{ required: true }]}><InputNumber min={1} max={4094} style={{ width: '100%' }} /></Form.Item>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="site_id" label="站点"><SiteSelect sites={sites} /></Form.Item>
          <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 新建 VRF */}
      <Modal title="新建 VRF" open={vrfModal} onCancel={() => setVrfModal(false)} onOk={submitVrf} okText="创建" cancelText="取消">
        <Form form={vrfForm} layout="vertical">
          <Form.Item name="name" label="VRF 名称" rules={[{ required: true }]}><Input placeholder="例如：prod" /></Form.Item>
          <Form.Item name="rd" label="Route Distinguisher"><Input placeholder="例如：65000:1" /></Form.Item>
          <Form.Item name="site_id" label="站点"><SiteSelect sites={sites} /></Form.Item>
          <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      <AddressImportDrawer
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={loadAll}
      />
    </div>
  )
}
