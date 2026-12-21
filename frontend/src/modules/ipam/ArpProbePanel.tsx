import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Badge, Button, Card, Col, Form, Input, InputNumber, message, Modal,
  Row, Select, Space, Statistic, Switch, Table, Tag, Tooltip, Typography,
} from 'antd'
import {
  DeleteOutlined, EditOutlined, PlayCircleOutlined, PlusOutlined, ReloadOutlined,
  UploadOutlined, WifiOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { ipamApi } from '@/api/ipam'
import { remoteApi } from '@/api/remote'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { ArpProbeConfig, ArpProbeRecord, ArpProbeScope } from '@/types/ipam'
import type { Credential } from '@/types/remote'
import type { Device, Site } from '@/types/assets'

/** ARP 在线探测面板：配置定时探测、执行探测、查看明细。 */
export default function ArpProbePanel({ onProbed }: { onProbed?: () => void }) {
  const [configs, setConfigs] = useState<ArpProbeConfig[]>([])
  const [records, setRecords] = useState<ArpProbeRecord[]>([])
  const [recordConfigId, setRecordConfigId] = useState<number | null>(null)
  const [recordTotal, setRecordTotal] = useState(0)
  const [recordPage, setRecordPage] = useState(1)
  const [recordPageSize, setRecordPageSize] = useState(20)
  const [recordKeyword, setRecordKeyword] = useState('')
  const [recordSearchText, setRecordSearchText] = useState('')
  const [recordsLoading, setRecordsLoading] = useState(false)
  const [devices, setDevices] = useState<Device[]>([])
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [sites, setSites] = useState<Site[]>([])
  const [loading, setLoading] = useState(false)
  const [runningId, setRunningId] = useState<number | null>(null)
  const [applyingId, setApplyingId] = useState<number | null>(null)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<ArpProbeConfig | null>(null)
  const [saving, setSaving] = useState(false)
  const [scheduler, setScheduler] = useState<{ running: boolean; check_interval_seconds: number } | null>(null)
  const [form] = Form.useForm()
  const probeScope = (Form.useWatch('scope', form) ?? 'device') as ArpProbeScope
  const watchedDeviceId = Form.useWatch<number | undefined>('device_id', form)

  const load = useCallback(() => {
    setLoading(true)
    Promise.all([
      ipamApi.arpProbes(),
      ipamApi.arpSchedulerStatus().catch(() => null),
    ])
      .then(([list, st]) => {
        setConfigs(list)
        setScheduler(st)
      })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    assetsApi.devices({ page: 1, page_size: 200 }).then((r) => setDevices(r.items)).catch(() => {})
    remoteApi.credentials().then(setCredentials).catch(() => {})
    assetsApi.sites().then(setSites).catch(() => {})
  }, [])

  const deviceName = (id: number | null) =>
    id === null ? '-' : devices.find((d) => d.id === id)?.name ?? `设备 #${id}`
  const selectedRecordConfig = configs.find((c) => c.id === recordConfigId)

  const openForm = (config: ArpProbeConfig | null) => {
    setEditing(config)
    if (config) {
      form.setFieldsValue({
        name: config.name,
        scope: config.scope ?? 'device',
        device_id: config.device_id ?? undefined,
        credential_id: config.credential_id ?? undefined,
        command: config.command ?? undefined,
        interval_minutes: config.interval_minutes,
        enabled: config.enabled,
        site_ids: config.site_ids,
      })
    } else {
      form.resetFields()
      form.setFieldsValue({ scope: 'device', interval_minutes: 10, enabled: true })
    }
    setModalOpen(true)
  }

  const submit = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      if (editing) {
        await ipamApi.updateArpProbe(editing.id, values)
        message.success('探测配置已更新')
      } else {
        await ipamApi.createArpProbe(values)
        message.success('探测配置已创建')
      }
      setModalOpen(false)
      form.resetFields()
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const runNow = async (config: ArpProbeConfig) => {
    setRunningId(config.id)
    try {
      const result = await ipamApi.runArpProbe(config.id, config.scope)
      const deviceSummary = result.scope === 'all'
        ? `，设备 ${result.devices_succeeded}/${result.devices_total} 成功`
        : ''
      const ipamSummary = result.ipam_created || result.ipam_skipped_no_prefix
        ? `；IPAM 新增 ${result.ipam_created} 个${result.ipam_skipped_no_prefix ? `，无匹配网段跳过 ${result.ipam_skipped_no_prefix} 个` : ''}`
        : ''
      message.success(
        `探测完成：去重后地址 ${result.total} 个，在线 ${result.online}，离线 ${result.offline}${deviceSummary}${ipamSummary}`
      )
      load()
      onProbed?.()
      if (recordConfigId === config.id) {
        void fetchRecords(config.id, recordPage, recordPageSize, recordKeyword)
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
      load()
    } finally {
      setRunningId(null)
    }
  }

  const fetchRecords = async (
    configId: number,
    page: number,
    pageSize: number,
    keyword: string,
  ) => {
    setRecordsLoading(true)
    try {
      const result = await ipamApi.arpProbeRecords(configId, {
        page,
        page_size: pageSize,
        keyword: keyword.trim() || undefined,
      })
      setRecords(result.items)
      setRecordTotal(result.total)
      setRecordPage(result.page)
      setRecordPageSize(result.page_size)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setRecordsLoading(false)
    }
  }

  const showRecords = async (config: ArpProbeConfig) => {
    setRecordConfigId(config.id)
    setRecordKeyword('')
    setRecordSearchText('')
    setRecordPage(1)
    await fetchRecords(config.id, 1, recordPageSize, '')
  }

  const applyToIpam = async (config: ArpProbeConfig) => {
    setApplyingId(config.id)
    try {
      const result = await ipamApi.applyArpProbe(config.id)
      message.success(
        `已应用到 IPAM：新增 ${result.created} 个，更新 ${result.updated} 个` +
        (result.skipped_no_prefix ? `，无匹配网段跳过 ${result.skipped_no_prefix} 个` : '')
      )
      load()
      onProbed?.()
      if (recordConfigId === config.id) {
        void fetchRecords(config.id, recordPage, recordPageSize, recordKeyword)
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setApplyingId(null)
    }
  }

  const remove = (config: ArpProbeConfig) => {
    Modal.confirm({
      title: `确认删除探测配置「${config.name}」？`,
      content: '删除后该配置不再定时探测，历史明细也会一并清除。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await ipamApi.deleteArpProbe(config.id)
          message.success('探测配置已删除')
          if (recordConfigId === config.id) {
            setRecordConfigId(null)
            setRecords([])
            setRecordTotal(0)
            setRecordKeyword('')
            setRecordSearchText('')
          }
          load()
        } catch (e) {
          message.error(apiErrorMessage(e))
        }
      },
    })
  }

  const columns: ColumnsType<ArpProbeConfig> = [
    { title: '名称', dataIndex: 'name' },
    {
      title: '探测范围', key: 'scope', width: 130,
      render: (_: unknown, r) => r.scope === 'all'
        ? <Tag color="purple">全量设备</Tag>
        : <Tag color="blue">指定设备</Tag>,
    },
    {
      title: '探测设备', dataIndex: 'device_id', width: 160,
      render: (v: number | null, r) => r.scope === 'all'
        ? <span style={{ color: '#999' }}>全部设备</span>
        : deviceName(v),
    },
    {
      title: '周期', dataIndex: 'interval_minutes', width: 110,
      render: (v: number) => `${v} 分钟`,
    },
    {
      title: '探测范围站点', dataIndex: 'site_ids',
      render: (v: number[]) =>
        v.length === 0
          ? <Tag>全部</Tag>
          : v.map((sid) => <Tag key={sid}>{sites.find((s) => s.id === sid)?.name ?? sid}</Tag>),
    },
    {
      title: '定时', dataIndex: 'enabled', width: 90,
      render: (v: boolean) => v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>,
    },
    {
      title: '最近执行', dataIndex: 'last_run_at', width: 200,
      render: (v: string | null, r) =>
        v ? (
          <Tooltip title={r.last_message ?? ''}>
            <span>{new Date(v).toLocaleString('zh-CN')}</span>
          </Tooltip>
        ) : <span style={{ color: '#999' }}>未执行</span>,
    },
    {
      title: '最近结果', key: 'result', width: 150,
      render: (_: unknown, r) =>
        r.last_status === 'success'
          ? <span>在线 {r.last_online_count} / {r.last_total_count}</span>
          : r.last_status === 'failed'
            ? <Tag color="red">失败</Tag>
            : '-',
    },
    {
      title: '操作', key: 'action', width: 260,
      render: (_: unknown, r) => (
        <Space size={0}>
          <Button
            type="link" size="small" icon={<PlayCircleOutlined />}
            loading={runningId === r.id}
            onClick={() => void runNow(r)}
          >
            立即探测
          </Button>
          <Button
            type="link" size="small" icon={<UploadOutlined />}
            loading={applyingId === r.id}
            onClick={() => void applyToIpam(r)}
          >
            应用到 IPAM
          </Button>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openForm(r)}>编辑</Button>
          <Button type="link" size="small" onClick={() => void showRecords(r)}>明细</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => remove(r)} />
        </Space>
      ),
    },
  ]

  const recordColumns: ColumnsType<ArpProbeRecord> = [
    { title: 'IP 地址', dataIndex: 'address', render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span> },
    { title: 'MAC', dataIndex: 'mac_address', render: (v: string | null) => v ?? '-' },
    {
      title: '来源设备', dataIndex: 'source_device_ids', width: 220,
      render: (v: number[] | undefined, r) => {
        const ids = v?.length ? v : (r.device_id ? [r.device_id] : [])
        return ids.length
          ? (
            <Space size={[0, 4]} wrap>
              {ids.map((id) => <Tag key={id}>{deviceName(id)}</Tag>)}
            </Space>
          )
          : '-'
      },
    },
    {
      title: '命中台账', dataIndex: 'ip_address_id',
      render: (v: number | null) => v ? <Tag color="blue">#{v}</Tag> : <Tag>未登记</Tag>,
    },
    { title: '探测时间', dataIndex: 'probed_at', render: (v: string) => new Date(v).toLocaleString('zh-CN') },
  ]

  const deviceCredentialOptions = (deviceId?: number) =>
    credentials
      .filter((c) => c.enabled && (deviceId === undefined || c.device_id === deviceId))
      .map((c) => ({ value: c.id, label: `${c.name}（${c.protocol.toUpperCase()} · ${c.username}）` }))

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card size="small">
            <Statistic title="探测配置" value={configs.length} prefix={<WifiOutlined />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic
              title="启用定时"
              value={configs.filter((c) => c.enabled).length}
              suffix={<Badge status={scheduler?.running ? 'processing' : 'default'} />}
            />
          </Card>
        </Col>
        <Col span={12}>
          <Card size="small">
            <Alert
              type="info"
              showIcon
              message={
                scheduler?.running
                  ? `定时调度运行中：每 ${scheduler.check_interval_seconds} 秒检查一次，到期即执行 ARP 查询`
                  : '定时调度未运行'
              }
              description="支持指定单台设备或全量设备逐台探测；任一设备观测到即判在线，同网段设备均未观测到才判离线。采集命令受只读白名单约束，不会改写设备配置。"
            />
          </Card>
        </Col>
      </Row>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Row align="middle" justify="space-between" style={{ marginBottom: 12 }}>
          <Typography.Text strong>探测配置</Typography.Text>
          <Space>
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openForm(null)}>新建探测配置</Button>
          </Space>
        </Row>
        <Table
          dataSource={configs}
          columns={columns}
          rowKey="id"
          size="middle"
          loading={loading}
          pagination={false}
          locale={{ emptyText: '暂无探测配置，点击「新建探测配置」开始' }}
        />
      </Card>

      <Card
        size="small"
        title={selectedRecordConfig ? `最近探测明细 · ${selectedRecordConfig.name}` : '最近探测明细'}
        extra={(
          <Space>
            <Input.Search
              allowClear
              enterButton="搜索"
              placeholder="搜索 IP / MAC / 原始行"
              style={{ width: 320 }}
              disabled={!recordConfigId}
              value={recordSearchText}
              onChange={(event) => {
                setRecordSearchText(event.target.value)
                if (!event.target.value) {
                  setRecordKeyword('')
                  setRecordPage(1)
                  if (recordConfigId) {
                    void fetchRecords(recordConfigId, 1, recordPageSize, '')
                  }
                }
              }}
              onSearch={(value) => {
                const next = value.trim()
                setRecordSearchText(next)
                setRecordKeyword(next)
                setRecordPage(1)
                if (recordConfigId) {
                  void fetchRecords(recordConfigId, 1, recordPageSize, next)
                }
              }}
            />
            <Button
              size="small" icon={<ReloadOutlined />} disabled={!recordConfigId}
              onClick={() => {
                if (recordConfigId) {
                  void fetchRecords(recordConfigId, recordPage, recordPageSize, recordKeyword)
                }
              }}
            >
              刷新明细
            </Button>
          </Space>
        )}
      >
        <Table
          dataSource={records}
          columns={recordColumns}
          rowKey="id"
          size="small"
          loading={recordsLoading}
          pagination={{
            current: recordPage,
            pageSize: recordPageSize,
            total: recordTotal,
            showSizeChanger: true,
            pageSizeOptions: ['10', '20', '50', '100'],
            showTotal: (total) => `共 ${total} 条`,
            onChange: (page, pageSize) => {
              if (!recordConfigId) return
              setRecordPage(page)
              setRecordPageSize(pageSize)
              void fetchRecords(recordConfigId, page, pageSize, recordKeyword)
            },
          }}
          locale={{ emptyText: recordConfigId ? '没有匹配的探测明细' : '点击配置行的「明细」查看探测结果' }}
        />
      </Card>

      <Modal
        title={editing ? `编辑探测配置：${editing.name}` : '新建探测配置'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => void submit()}
        confirmLoading={saving}
        okText={editing ? '保存' : '创建'}
        cancelText="取消"
        destroyOnClose
      >
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="命令留空时按设备类型自动选择（华为 / 华三 / 通用为 display arp，思科为 show ip arp）。只允许 display / show 开头的只读查询命令。"
        />
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="name" label="配置名称" rules={[{ required: true, message: '请填写配置名称' }]}>
            <Input placeholder="例如：核心交换机 ARP 探测" />
          </Form.Item>
          <Form.Item name="scope" label="探测设备范围" rules={[{ required: true, message: '请选择探测范围' }]}>
            <Select
              onChange={(value: ArpProbeScope) => {
                if (value === 'all') form.setFieldsValue({ device_id: undefined, credential_id: undefined })
              }}
              options={[
                { value: 'device', label: '指定设备（读取该设备 ARP 表）' },
                { value: 'all', label: '全量设备（逐台读取 ARP 表）' },
              ]}
            />
          </Form.Item>
          {probeScope === 'device' ? (
            <>
              <Form.Item name="device_id" label="探测设备" rules={[{ required: true, message: '请选择探测设备' }]}>
                <Select
                  showSearch
                  optionFilterProp="label"
                  placeholder="选择用于读取 ARP 表的设备"
                  onChange={() => form.setFieldsValue({ credential_id: undefined })}
                  options={devices.map((d) => ({ value: d.id, label: `${d.name}${d.management_ip ? `（${d.management_ip}）` : ''}` }))}
                />
              </Form.Item>
              <Form.Item
                name="credential_id"
                label="探测凭据"
                extra="留空则自动选用该设备优先级最高的启用凭据"
              >
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  placeholder="选择登录凭据"
                  options={deviceCredentialOptions(watchedDeviceId)}
                />
              </Form.Item>
            </>
          ) : (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="全量设备模式将依次登录所有设备读取 ARP 表"
              description="每台设备自动选用自己的最高优先级启用凭据；单台失败只记入该设备错误，不影响其它设备结果。"
            />
          )}
          <Form.Item name="command" label="ARP 查询命令" extra="留空按设备 CLI 类型自动选择">
            <Input placeholder="例如：display arp" />
          </Form.Item>
          <Form.Item name="interval_minutes" label="探测周期（分钟）" rules={[{ required: true }]}>
            <InputNumber min={1} max={1440} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="site_ids" label="探测范围站点" extra="留空表示全量 IP">
            <Select
              mode="multiple"
              allowClear
              placeholder="不选则探测全部 IP"
              options={sites.map((s) => ({ value: s.id, label: s.name }))}
            />
          </Form.Item>
          <Form.Item name="enabled" label="启用定时调度" valuePropName="checked">
            <Switch checkedChildren="启用" unCheckedChildren="停用" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
