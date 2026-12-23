import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Col, Collapse, Descriptions, Divider, Drawer, Form, Input, InputNumber,
  message, Modal, Popconfirm, Progress, Row, Select, Space, Statistic, Table, Tabs, Tag,
  Tooltip, Upload,
} from 'antd'
import type { TableProps } from 'antd'
import {
  AlertOutlined, DeleteOutlined, EditOutlined, FileSearchOutlined, PlusOutlined,
  QrcodeOutlined, ReloadOutlined, SettingOutlined, ThunderboltOutlined, UnorderedListOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import { printersApi } from '@/api/printers'
import { apiErrorMessage } from '@/api/client'
import type {
  Consumable, Printer, PrinterAiDiagnosis, PrinterAlert, PrinterAlertSetting,
  PrinterCost, PrinterDiagnosis, PrinterDiagnosisItem, PrinterDriver,
  PrinterFaultEpisode, PrinterInspection, PrinterOidSuggestion, PrinterQueue,
  PrinterReliabilityItem, PrinterReliabilityOverview, PrinterStatusEvent,
  PrinterTimeline, TestPrintRecord,
} from '@/types/printers'
import { PRINTER_STATUS_LABELS } from '@/types/printers'

const STATUS_COLORS: Record<string, string> = {
  online: 'green', printing: 'blue', error: 'red', offline: 'default', unknown: 'orange',
}

const DIAGNOSIS_SEVERITY = {
  error: { color: 'red', label: '严重', alert: 'error' },
  warning: { color: 'orange', label: '提醒', alert: 'warning' },
  info: { color: 'blue', label: '提示', alert: 'success' },
} as const

const severityMeta = (severity: string) =>
  DIAGNOSIS_SEVERITY[severity as keyof typeof DIAGNOSIS_SEVERITY] ?? DIAGNOSIS_SEVERITY.info

const diagnosisAlertType = (report: PrinterDiagnosis): 'error' | 'warning' | 'success' => {
  if (report.findings.some((item) => item.severity === 'error')) return 'error'
  if (report.findings.some((item) => item.severity === 'warning')) return 'warning'
  return 'success'
}

const minuteText = (value: number | null | undefined) =>
  value === null || value === undefined ? '-' : `${value} 分钟`

const availabilityColor = (value: number | null) =>
  value === null ? 'default' : value >= 95 ? 'green' : value >= 80 ? 'orange' : 'red'

const eventSourceLabel = (source: string) => ({
  poll: '定时采集', manual: '手动刷新', inspection: '自动巡检',
}[source] ?? source)

const CONFIDENCE_COLORS: Record<string, string> = {
  high: 'green', medium: 'orange', low: 'default',
}

const compatibilityColor = (score: number) =>
  score >= 80 ? 'green' : score >= 60 ? 'orange' : 'red'

type DetailTab = 'overview' | 'diagnosis' | 'history' | 'consumables' | 'cost' | 'tests'

export default function Printers() {
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<Printer[]>([])
  const [stats, setStats] = useState({ total: 0, online: 0, offline: 0, error: 0, low_toner: 0, open_alerts: 0 })
  const [keyword, setKeyword] = useState('')
  const [statusFilter, setStatusFilter] = useState<string | undefined>()
  const [form] = Form.useForm()
  const [editTarget, setEditTarget] = useState<Printer | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [detail, setDetail] = useState<Printer | null>(null)
  const [detailTab, setDetailTab] = useState<DetailTab>('overview')
  const [consumables, setConsumables] = useState<Consumable[]>([])
  const [cost, setCost] = useState<PrinterCost | null>(null)
  const [tests, setTests] = useState<TestPrintRecord[]>([])
  const [drivers, setDrivers] = useState<PrinterDriver[]>([])
  const [alerts, setAlerts] = useState<PrinterAlert[]>([])
  const [setting, setSetting] = useState<PrinterAlertSetting | null>(null)
  const [settingOpen, setSettingOpen] = useState(false)
  const [settingForm] = Form.useForm()
  const [consumableForm] = Form.useForm()
  const [changeForm] = Form.useForm()
  const [driverForm] = Form.useForm()
  const [trackingId, setTrackingId] = useState<number | null>(null)
  const [diagnosis, setDiagnosis] = useState<PrinterDiagnosis | null>(null)
  const [diagnosing, setDiagnosing] = useState(false)
  const [aiReport, setAiReport] = useState<PrinterAiDiagnosis | null>(null)
  const [aiAnalyzing, setAiAnalyzing] = useState(false)
  const [queueOpen, setQueueOpen] = useState(false)
  const [queue, setQueue] = useState<PrinterQueue | null>(null)
  const [queueLoading, setQueueLoading] = useState(false)
  const [queueTargetId, setQueueTargetId] = useState<number | null>(null)
  const [reliability, setReliability] = useState<PrinterReliabilityOverview | null>(null)
  const [timeline, setTimeline] = useState<PrinterTimeline | null>(null)
  const [historyDays, setHistoryDays] = useState(30)
  const [inspections, setInspections] = useState<PrinterInspection[]>([])
  const [inspectionReport, setInspectionReport] = useState<PrinterInspection | null>(null)
  const [inspecting, setInspecting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [list, dash, driverList, alertList, cfg, rel, reports] = await Promise.all([
        printersApi.list({ keyword: keyword || undefined, status: statusFilter }),
        printersApi.dashboard(),
        printersApi.drivers(),
        printersApi.alerts(),
        printersApi.alertSetting(),
        printersApi.reliability(historyDays),
        printersApi.inspections(),
      ])
      setItems(list)
      setStats(dash)
      setDrivers(driverList)
      setAlerts(alertList.items)
      setSetting(cfg)
      setReliability(rel)
      setInspections(reports)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [keyword, statusFilter, historyDays])

  useEffect(() => { void load() }, [load])

  const loadDetailData = useCallback(async (printer: Printer) => {
    try {
      const [cs, ct, ts, tl] = await Promise.all([
        printersApi.consumables(printer.id), printersApi.cost(printer.id),
        printersApi.testPrints(printer.id), printersApi.timeline(printer.id, historyDays),
      ])
      setConsumables(cs)
      setCost(ct)
      setTests(ts)
      setTimeline(tl)
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }, [historyDays])

  useEffect(() => {
    if (detail) void loadDetailData(detail)
  }, [detail, loadDetailData])

  const openDetail = (printer: Printer, tab: DetailTab = 'overview') => {
    if (detail?.id !== printer.id) {
      setDiagnosis(null)
      setAiReport(null)
      setTimeline(null)
    }
    setDetail(printer)
    setDetailTab(tab)
    void loadDetailData(printer)
  }

  const refreshDetail = async () => {
    if (!detail) return
    try {
      const fresh = await printersApi.get(detail.id)
      setDetail(fresh)
      await Promise.all([load(), loadDetailData(fresh)])
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const openCreate = () => {
    setEditTarget(null)
    form.resetFields()
    form.setFieldsValue({ snmp_community: 'public', snmp_timeout: 2, print_port: 9100, enabled: true })
    setFormOpen(true)
  }

  const openEdit = (printer: Printer) => {
    setEditTarget(printer)
    form.setFieldsValue({ ...printer, pjl_password: undefined, clear_pjl_password: false })
    setFormOpen(true)
  }

  const savePrinter = async () => {
    const values = await form.validateFields()
    // PJL 密码：勾选清除时提交空串；否则仅在新输入时提交，留空表示不改动
    const clearPjl = values.clear_pjl_password === true
    const pjlInput = typeof values.pjl_password === 'string' ? values.pjl_password.trim() : ''
    delete values.clear_pjl_password
    if (clearPjl) values.pjl_password = ''
    else if (pjlInput) values.pjl_password = pjlInput
    else delete values.pjl_password
    setSaving(true)
    try {
      if (editTarget) await printersApi.update(editTarget.id, values)
      else await printersApi.create(values)
      message.success(editTarget ? '打印机已更新' : '打印机已添加')
      setFormOpen(false)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const removePrinter = async (printer: Printer) => {
    try {
      await printersApi.remove(printer.id)
      message.success('打印机已删除')
      if (detail?.id === printer.id) setDetail(null)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const refreshOne = async (printer: Printer) => {
    try {
      await printersApi.refresh(printer.id)
      message.success('状态已刷新')
      await load()
      if (detail?.id === printer.id) await refreshDetail()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const refreshAll = async () => {
    try {
      const res = await printersApi.refreshAll()
      message.success(`已采集 ${res.refreshed} 台打印机`)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const loadQueue = async (printerId: number) => {
    setQueueLoading(true)
    try {
      const res = await printersApi.queue(printerId)
      setQueue(res)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setQueueLoading(false)
    }
  }

  const openQueue = (printer: Printer) => {
    setQueue(null)
    setQueueTargetId(printer.id)
    setQueueOpen(true)
    void loadQueue(printer.id)
  }

  const clearJobs = async (printer: Printer) => {
    try {
      const res = await printersApi.clearJobs(printer.id)
      if (res.ok) message.success(res.message)
      else message.error(`${res.message}${res.detail ? `：${res.detail}` : ''}`)
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const runDiagnosis = async (printer: Printer) => {
    setDiagnosing(true)
    openDetail(printer, 'diagnosis')
    setDiagnosis(null)
    try {
      const report = await printersApi.diagnose(printer.id)
      setDiagnosis(report)
      message.success('诊断完成')
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setDiagnosing(false)
    }
  }

  const runAiDiagnosis = async (printer: Printer) => {
    setAiAnalyzing(true)
    setAiReport(null)
    try {
      const report = await printersApi.aiDiagnose(printer.id)
      setAiReport(report)
      if (report.source === 'ai') message.success('AI 兼容分析完成')
      else message.info('AI 未启用或调用失败，已显示规则建议')
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setAiAnalyzing(false)
    }
  }

  const verifyOidSuggestion = async (printer: Printer, suggestion: PrinterOidSuggestion) => {
    try {
      const result = await printersApi.probeOid(printer.id, suggestion.oid)
      setAiReport((prev) => prev ? {
        ...prev,
        oid_suggestions: prev.oid_suggestions.map((item) =>
          item.oid === suggestion.oid
            ? { ...item, verified: result.ok, value: result.value }
            : item
        ),
      } : prev)
      if (result.ok) message.success(`OID 返回值：${result.value ?? '空字符串'}`)
      else message.warning('该 OID 未返回数据，请不要应用覆盖')
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const applyOidSuggestion = async (printer: Printer, suggestion: PrinterOidSuggestion) => {
    if (!suggestion.verified) {
      message.warning('请先验证该 OID 可返回数据')
      return
    }
    try {
      const updated = await printersApi.applyOid(printer.id, suggestion.key, suggestion.oid)
      setDetail(updated)
      await load()
      message.success(`已应用 ${suggestion.key} 的 OID 覆盖`)
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const runInspection = async () => {
    setInspecting(true)
    try {
      const report = await printersApi.runInspection()
      message.success(`巡检完成：${report.summary ?? '已生成报告'}`)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setInspecting(false)
    }
  }

  // 测试打印闭环：发起后轮询追踪结果 30 秒，明确提示成功/失败原因
  const startTestPrint = async (printer: Printer) => {
    try {
      const record = await printersApi.testPrint(printer.id)
      setTrackingId(record.id)
      message.info('测试页已发送，正在追踪出纸与状态…')
      openDetail(printer, 'tests')
      const deadline = Date.now() + 32000
      while (Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 2000))
        const records = await printersApi.testPrints(printer.id)
        setTests(records)
        const latest = records.find((r) => r.id === record.id)
        if (latest?.status === 'success') {
          message.success(latest.message ?? '测试打印成功：设备已正常出纸，状态恢复就绪')
          setTrackingId(null)
          await load()
          return
        }
        if (latest?.status === 'failed') {
          message.error(latest.message ?? '测试打印失败，请继续排查')
          setTrackingId(null)
          return
        }
      }
      message.warning('测试打印仍在处理中，请稍后查看测试记录')
      setTrackingId(null)
    } catch (e) {
      message.error(apiErrorMessage(e))
      setTrackingId(null)
    }
  }

  const saveSetting = async () => {
    const values = await settingForm.validateFields()
    try {
      await printersApi.saveAlertSetting(values)
      message.success('告警推送设置已保存')
      setSettingOpen(false)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const saveConsumable = async () => {
    if (!detail) return
    const values = await consumableForm.validateFields()
    try {
      await printersApi.addConsumable(detail.id, values)
      consumableForm.resetFields()
      message.success('耗材型号已添加')
      await loadDetailData(detail)
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const saveChange = async () => {
    if (!detail) return
    const values = await changeForm.validateFields()
    try {
      await printersApi.addConsumableChange(detail.id, values)
      changeForm.resetFields()
      message.success('耗材更换已登记')
      await loadDetailData(detail)
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const uploadDriver = async (file: File) => {
    const values = await driverForm.validateFields()
    const form = new FormData()
    form.append('name', values.name)
    form.append('brand', values.brand)
    form.append('model', values.model ?? '')
    form.append('version', values.version ?? '')
    form.append('file', file)
    try {
      await printersApi.uploadDriver(form)
      message.success('驱动包已上传')
      driverForm.resetFields()
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
    return false
  }

  const columns: TableProps<Printer>['columns'] = [
    { title: '资产编号', dataIndex: 'code', width: 130, sorter: (a, b) => a.code.localeCompare(b.code) },
    { title: '打印机', dataIndex: 'name', render: (_v, r) => (
      <Button type="link" style={{ padding: 0 }} onClick={() => openDetail(r)}>{r.name}</Button>
    ) },
    { title: '品牌/型号', key: 'model', render: (_v, r) => `${r.brand ?? '-'} ${r.model ?? ''}`.trim() },
    { title: 'IP / 位置', key: 'ip', render: (_v, r) => <>{r.ip}<br /><span style={{ color: '#888', fontSize: 12 }}>{r.location ?? '-'}</span></> },
    {
      title: '状态', dataIndex: 'status', width: 96,
      render: (v: string) => <Tag color={STATUS_COLORS[v] ?? 'default'}>{PRINTER_STATUS_LABELS[v] ?? v}</Tag>,
    },
    {
      title: '碳粉/墨水', dataIndex: 'toner_percent', width: 110,
      render: (v: number | null) => v === null ? '-' : (
        <Progress percent={v} size="small" status={v <= 10 ? 'exception' : v <= 20 ? 'active' : 'normal'}
          strokeColor={v <= 10 ? '#ff4d4f' : v <= 20 ? '#faad14' : '#52c41a'} />
      ),
    },
    { title: '总印量', dataIndex: 'total_pages', width: 90, sorter: (a, b) => a.total_pages - b.total_pages },
    { title: '最近故障', dataIndex: 'last_error', render: (v: string | null) => v ? <Tag color="red">{v}</Tag> : '-' },
    {
      title: '操作', key: 'actions', width: 360,
      render: (_v, r) => (
        <Space size={2} wrap>
          <Tooltip title="立即采集"><Button size="small" icon={<ReloadOutlined />} onClick={() => void refreshOne(r)} /></Tooltip>
          <Tooltip title="一键诊断（设备侧）"><Button size="small" icon={<FileSearchOutlined />}
            loading={diagnosing && detail?.id === r.id} onClick={() => void runDiagnosis(r)}>诊断</Button></Tooltip>
          <Tooltip title="查看设备内部打印队列"><Button size="small" icon={<UnorderedListOutlined />}
            onClick={() => openQueue(r)}>看队列</Button></Tooltip>
          <Tooltip title="远程清空队列"><Button size="small" onClick={() => void clearJobs(r)}>清队列</Button></Tooltip>
          <Tooltip title="测试打印并验证"><Button size="small" type="primary" ghost loading={trackingId !== null}
            onClick={() => void startTestPrint(r)}>测试打印</Button></Tooltip>
          <Tooltip title="编辑"><Button size="small" icon={<EditOutlined />} onClick={() => openEdit(r)} /></Tooltip>
          <Popconfirm title="确认删除这台打印机？" onConfirm={() => void removePrinter(r)}>
            <Button size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  const detailColumns: TableProps<PrinterAlert>['columns'] = [
    { title: '故障', dataIndex: 'message' },
    { title: '次数', dataIndex: 'count', width: 70 },
    { title: '最近', dataIndex: 'last_at', width: 170 },
  ]

  const diagnosisColumns: TableProps<PrinterDiagnosisItem>['columns'] = [
    { title: '检查项', dataIndex: 'label', width: 150 },
    { title: '结果', dataIndex: 'value' },
    { title: '判定', dataIndex: 'ok', width: 100, render: (v: boolean | null) => (
      v === null ? <Tag>仅供参考</Tag> : v ? <Tag color="success">正常</Tag> : <Tag color="error">异常</Tag>
    ) },
  ]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Row gutter={[12, 12]}>
        {[
          { title: '打印机总数', value: stats.total, color: '#1677ff' },
          { title: '在线/打印中', value: stats.online, color: '#52c41a' },
          { title: '离线', value: stats.offline, color: '#8c8c8c' },
          { title: '故障', value: stats.error, color: '#ff4d4f' },
          { title: '碳粉偏低', value: stats.low_toner, color: '#faad14' },
          { title: '未关闭告警', value: stats.open_alerts, color: '#722ed1' },
        ].map((card) => (
          <Col key={card.title} xs={12} sm={8} md={6} lg={4}>
            <Card size="small"><Statistic title={card.title} value={card.value} valueStyle={{ color: card.color }} /></Card>
          </Col>
        ))}
      </Row>

      {stats.error > 0 && (
        <Alert type="error" showIcon icon={<AlertOutlined />}
          message={`当前有 ${stats.error} 台打印机处于故障状态`}
          description="请查看列表中的「最近故障」列与告警记录，必要时先远程清队列再测试打印。" />
      )}

      <Card size="small">
        <Space wrap style={{ marginBottom: 12 }}>
          <Input.Search allowClear placeholder="编号/名称/IP/位置" value={keyword}
            onChange={(e) => setKeyword(e.target.value)} onSearch={() => void load()}
            style={{ width: 240 }} />
          <Select allowClear placeholder="状态筛选" value={statusFilter} onChange={setStatusFilter}
            style={{ width: 130 }}
            options={Object.entries(PRINTER_STATUS_LABELS).map(([value, label]) => ({ value, label }))} />
          <Button icon={<ReloadOutlined />} onClick={() => void refreshAll()}>刷新全部</Button>
          <Button icon={<SettingOutlined />} onClick={() => {
            settingForm.setFieldsValue(setting ?? undefined)
            setSettingOpen(true)
          }}>告警设置</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>新增打印机</Button>
        </Space>
        <Table<Printer> rowKey="id" size="small" loading={loading} dataSource={items}
          columns={columns} pagination={{ pageSize: 10, showSizeChanger: true }}
          scroll={{ x: 1170 }} />
      </Card>

      <Tabs items={[
        {
          key: 'reliability', label: '运行趋势',
          children: (
            <Card size="small" extra={<Space>
              <span>统计范围</span>
              <Select value={historyDays} onChange={setHistoryDays} style={{ width: 100 }}
                options={[{ value: 7, label: '近 7 天' }, { value: 30, label: '近 30 天' }, { value: 90, label: '近 90 天' }]} />
            </Space>}>
              {reliability ? (
                <>
                  <Row gutter={12}>
                    <Col span={4}><Card size="small"><Statistic title="纳入统计" value={reliability.summary.printer_count} /></Card></Col>
                    <Col span={4}><Card size="small"><Statistic title="故障次数" value={reliability.summary.fault_count} valueStyle={{ color: '#ff4d4f' }} /></Card></Col>
                    <Col span={4}><Card size="small"><Statistic title="平均 MTTR" value={minuteText(reliability.summary.mttr_minutes)} /></Card></Col>
                    <Col span={4}><Card size="small"><Statistic title="平均可用率" value={reliability.summary.availability_percent === null ? '-' : `${reliability.summary.availability_percent}%`} /></Card></Col>
                    <Col span={8}><Card size="small"><Statistic title="累计停机" value={minuteText(reliability.summary.downtime_minutes)} valueStyle={{ color: '#faad14' }} /></Card></Col>
                  </Row>
                  <Divider orientation="left">设备可靠性</Divider>
                  <Table<PrinterReliabilityItem> rowKey="printer_id" size="small" pagination={false}
                    dataSource={reliability.items}
                    columns={[
                      { title: '打印机', dataIndex: 'printer_name', render: (_v, r) => {
                        const target = items.find((item) => item.id === r.printer_id)
                        return target ? (
                          <Button type="link" style={{ padding: 0 }} onClick={() => openDetail(target, 'history')}>
                            {r.printer_name}
                          </Button>
                        ) : r.printer_name
                      } },
                      { title: 'IP', dataIndex: 'ip', width: 140 },
                      { title: '当前状态', dataIndex: 'status', width: 100,
                        render: (v: string) => <Tag color={STATUS_COLORS[v] ?? 'default'}>{PRINTER_STATUS_LABELS[v] ?? v}</Tag> },
                      { title: '故障次数', width: 90, render: (_v, r) => r.stats.fault_count },
                      { title: 'MTTR', width: 100, render: (_v, r) => minuteText(r.stats.mttr_minutes) },
                      { title: '可用率', width: 100, render: (_v, r) => (
                        <Tag color={availabilityColor(r.stats.availability_percent)}>
                          {r.stats.availability_percent === null ? '-' : `${r.stats.availability_percent}%`}
                        </Tag>
                      ) },
                      { title: '故障率', width: 110, render: (_v, r) => `${r.stats.fault_rate_per_day} 次/天` },
                      { title: '停机时长', width: 110, render: (_v, r) => minuteText(r.stats.downtime_minutes) },
                    ]} />
                  <Divider orientation="left">每日故障与停机趋势</Divider>
                  <Table rowKey="date" size="small" pagination={false} dataSource={reliability.trend}
                    columns={[
                      { title: '日期', dataIndex: 'date', width: 120 },
                      { title: '故障次数', dataIndex: 'faults', width: 100,
                        render: (v: number) => v > 0 ? <Tag color="red">{v}</Tag> : '-' },
                      { title: '停机（分钟）', dataIndex: 'downtime_minutes', width: 190,
                        render: (v: number) => <Space>
                          <span>{v}</span>
                          <Progress percent={Math.min(100, Math.round(v / 1440 * 100))} size="small"
                            showInfo={false} style={{ width: 100 }} />
                        </Space> },
                      { title: '状态事件', dataIndex: 'events', width: 100 },
                    ]} />
                </>
              ) : <div style={{ color: '#999', textAlign: 'center', padding: 24 }}>暂无统计数据</div>}
            </Card>
          ),
        },
        {
          key: 'inspections', label: '自动巡检',
          children: (
            <Card size="small" extra={<Button type="primary" loading={inspecting}
              onClick={() => void runInspection()}>立即巡检</Button>}>
              <Table<PrinterInspection> rowKey="id" size="small" pagination={{ pageSize: 10 }}
                dataSource={inspections}
                columns={[
                  { title: '报告', dataIndex: 'id', width: 80 },
                  { title: '触发', dataIndex: 'trigger', width: 100,
                    render: (v: string) => <Tag color={v === 'manual' ? 'blue' : 'default'}>{v === 'manual' ? '手动' : '定时'}</Tag> },
                  { title: '巡检摘要', dataIndex: 'summary' },
                  { title: '异常设备', width: 130,
                    render: (_v, r) => <Space size={4}>
                      {r.error > 0 && <Tag color="red">故障 {r.error}</Tag>}
                      {r.offline > 0 && <Tag>离线 {r.offline}</Tag>}
                      {r.low_toner > 0 && <Tag color="orange">碳粉低 {r.low_toner}</Tag>}
                      {r.error === 0 && r.offline === 0 && r.low_toner === 0 && <Tag color="green">正常</Tag>}
                    </Space> },
                  { title: '开始时间', dataIndex: 'started_at', width: 170 },
                  { title: '操作', key: 'op', width: 90, render: (_v, r) => (
                    <Button size="small" onClick={() => setInspectionReport(r)}>查看</Button>
                  ) },
                ]} />
            </Card>
          ),
        },
        {
          key: 'drivers', label: '品牌驱动库',
          children: (
            <Card size="small">
              <Form form={driverForm} layout="inline" style={{ marginBottom: 12 }}>
                <Form.Item name="name" rules={[{ required: true, message: '请输入驱动名称' }]}>
                  <Input placeholder="驱动名称，如 HP Universal Print Driver" style={{ width: 240 }} />
                </Form.Item>
                <Form.Item name="brand" rules={[{ required: true, message: '请输入品牌' }]}>
                  <Input placeholder="品牌" style={{ width: 120 }} />
                </Form.Item>
                <Form.Item name="model"><Input placeholder="适用型号" style={{ width: 140 }} /></Form.Item>
                <Form.Item name="version"><Input placeholder="版本" style={{ width: 100 }} /></Form.Item>
                <Upload accept=".zip,.exe,.inf,.cab,.msi" showUploadList={false}
                  beforeUpload={(file) => void uploadDriver(file as File)}>
                  <Button icon={<UploadOutlined />}>上传驱动包</Button>
                </Upload>
              </Form>
              <Table<PrinterDriver> rowKey="id" size="small" dataSource={drivers} pagination={false}
                columns={[
                  { title: '名称', dataIndex: 'name' },
                  { title: '品牌', dataIndex: 'brand', width: 100 },
                  { title: '型号', dataIndex: 'model' },
                  { title: '版本', dataIndex: 'version' },
                  { title: '文件', dataIndex: 'file_name' },
                  { title: '大小', dataIndex: 'file_size', width: 100,
                    render: (v: number) => `${Math.round(v / 1024)} KB` },
                  { title: '操作', key: 'op', width: 130, render: (_v, r) => (
                    <Space size={2}>
                      <Button size="small" href={printersApi.driverDownloadUrl(r.id)}>下载</Button>
                      <Popconfirm title="删除该驱动？" onConfirm={async () => {
                        try { await printersApi.removeDriver(r.id); await load() }
                        catch (e) { message.error(apiErrorMessage(e)) }
                      }}>
                        <Button size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ) },
                ]} />
            </Card>
          ),
        },
        {
          key: 'alerts', label: <span>告警记录 {stats.open_alerts > 0 && <Tag color="red">{stats.open_alerts}</Tag>}</span>,
          children: (
            <Card size="small">
              <Table<PrinterAlert> rowKey="id" size="small" dataSource={alerts} pagination={{ pageSize: 10 }}
                columns={[
                  ...detailColumns,
                  { title: '打印机', dataIndex: 'printer_name', width: 140 },
                  { title: '级别', dataIndex: 'level', width: 80,
                    render: (v: string) => <Tag color={v === 'error' ? 'red' : 'orange'}>{v === 'error' ? '故障' : '提醒'}</Tag> },
                  { title: '确认', key: 'confirmations', width: 110, render: (_v, r) =>
                    r.pushed_at ? <Tag color="green">已推送</Tag> : (
                      r.pending_since ? <Tag color="orange">待确认 {r.confirmations}</Tag> : '-'
                    ) },
                  { title: '推送', dataIndex: 'pushed_at', width: 160, render: (v: string | null) => v ?? '未推送' },
                  { title: '状态', dataIndex: 'resolved_at', width: 90,
                    render: (v: string | null) => v ? <Tag>已关闭</Tag> : <Tag color="red">未处理</Tag> },
                  { title: '操作', key: 'op', width: 90, render: (_v, r) => r.resolved_at ? null : (
                    <Button size="small" onClick={async () => {
                      try { await printersApi.resolveAlert(r.id); await load() }
                      catch (e) { message.error(apiErrorMessage(e)) }
                    }}>关闭</Button>
                  ) },
                ]} />
            </Card>
          ),
        },
      ]} />

      <Drawer title={detail ? `${detail.name} · ${detail.ip}` : '打印机详情'}
        width={Math.min(860, typeof window !== 'undefined' ? window.innerWidth - 24 : 860)}
        open={!!detail} onClose={() => setDetail(null)}
        extra={<Space>
          <Button icon={<FileSearchOutlined />} loading={diagnosing} disabled={!detail}
            onClick={() => { if (detail) void runDiagnosis(detail) }}>一键诊断</Button>
          <Button icon={<QrcodeOutlined />} href={detail ? printersApi.qrcodeUrl(detail.id) : '#'} target="_blank">自助二维码</Button>
          <Button icon={<ReloadOutlined />} onClick={() => void refreshDetail()}>刷新</Button>
        </Space>}>
        {detail && (
          <Tabs activeKey={detailTab} onChange={(key) => setDetailTab(key as DetailTab)} items={[
            {
              key: 'overview', label: '概览与远程操作',
              children: (
                <>
                  <Descriptions bordered size="small" column={2}>
                    <Descriptions.Item label="资产编号">{detail.code}</Descriptions.Item>
                    <Descriptions.Item label="状态"><Tag color={STATUS_COLORS[detail.status] ?? 'default'}>
                      {PRINTER_STATUS_LABELS[detail.status] ?? detail.status}</Tag></Descriptions.Item>
                    <Descriptions.Item label="品牌型号">{detail.brand} {detail.model}</Descriptions.Item>
                    <Descriptions.Item label="位置">{detail.location ?? '-'}</Descriptions.Item>
                    <Descriptions.Item label="MAC">{detail.mac ?? '-'}</Descriptions.Item>
                    <Descriptions.Item label="打印端口">{detail.print_port}</Descriptions.Item>
                    <Descriptions.Item label="碳粉/墨水">{detail.toner_percent ?? '-'}%</Descriptions.Item>
                    <Descriptions.Item label="成像单元">{detail.drum_percent ?? '-'}%</Descriptions.Item>
                    <Descriptions.Item label="总印量">{detail.total_pages}</Descriptions.Item>
                    <Descriptions.Item label="最近采集">{detail.last_seen_at ?? '-'}</Descriptions.Item>
                    <Descriptions.Item label="最近故障" span={2}>{detail.last_error ?? '无'}</Descriptions.Item>
                    <Descriptions.Item label="PJL 作业密码">
                      <Tag color={detail.has_pjl_password ? 'green' : 'default'}>
                        {detail.has_pjl_password ? '已设置（清队列自动携带）' : '未设置'}
                      </Tag>
                    </Descriptions.Item>
                    <Descriptions.Item label="备注" span={2}>{detail.notes ?? '-'}</Descriptions.Item>
                  </Descriptions>
                  <Divider orientation="left">远程操作</Divider>
                  <Space wrap>
                    <Button icon={<UnorderedListOutlined />} onClick={() => openQueue(detail)}>查看队列</Button>
                    <Button icon={<ThunderboltOutlined />} onClick={() => void clearJobs(detail)}>清空打印队列 / 复位</Button>
                    <Button type="primary" loading={trackingId !== null} onClick={() => void startTestPrint(detail)}>测试打印并验证</Button>
                    {detail.admin_url && <Button href={detail.admin_url} target="_blank">打开管理后台</Button>}
                    <Button href={printersApi.configPackageUrl(detail.id)}>下载一键直连包</Button>
                  </Space>
                  <Divider orientation="left">绑定驱动</Divider>
                  <Select allowClear style={{ width: 320 }} placeholder="选择驱动包"
                    value={detail.driver_id ?? undefined}
                    options={drivers.map((d) => ({ value: d.id, label: `${d.brand} ${d.model ?? ''} · ${d.name}` }))}
                    onChange={async (driverId) => {
                      try {
                        const updated = await printersApi.bindDriver(detail.id, driverId ?? null)
                        setDetail(updated)
                        message.success('驱动绑定已更新')
                      } catch (e) { message.error(apiErrorMessage(e)) }
                    }} />
                </>
              ),
            },
            {
              key: 'diagnosis', label: '一键诊断',
              children: diagnosing ? (
                <div style={{ color: '#999', textAlign: 'center', padding: 24 }}>
                  正在执行网络、端口与 SNMP 深采，请稍候…
                </div>
              ) : diagnosis ? (
                <>
                  <Space wrap style={{ marginBottom: 12 }}>
                    <Button type="primary" loading={aiAnalyzing} disabled={!detail}
                      onClick={() => { if (detail) void runAiDiagnosis(detail) }}>
                      AI 兼容分析
                    </Button>
                    <span style={{ color: '#888', fontSize: 12 }}>
                      未配置 AI 时自动使用规则建议；OID 覆盖需人工验证后应用。
                    </span>
                  </Space>
                  {aiReport && (
                    <Card size="small" style={{ marginBottom: 12 }}>
                      <Space wrap style={{ marginBottom: 8 }}>
                        <Tag color={aiReport.source === 'ai' ? 'blue' : 'orange'}>
                          {aiReport.source === 'ai' ? 'AI 分析' : '规则降级'}
                        </Tag>
                        <Tag>品牌：{aiReport.brand_guess}</Tag>
                        <Tag color={compatibilityColor(aiReport.compatibility_score)}>
                          兼容度 {aiReport.compatibility_score}
                        </Tag>
                      </Space>
                      <Alert type="info" showIcon message={aiReport.summary}
                        description={`分析时间：${aiReport.generated_at} · 设备：${aiReport.printer_name}`} />
                      <Divider orientation="left">AI 兼容发现</Divider>
                      {aiReport.findings.length ? aiReport.findings.map((finding, index) => {
                        const meta = severityMeta(finding.severity)
                        return (
                          <div key={`${finding.title}-${index}`} style={{ marginBottom: 6 }}>
                            <Tag color={meta.color}>{meta.label}</Tag>
                            <strong>{finding.title}</strong>
                            <div style={{ color: '#666' }}>{finding.detail}</div>
                          </div>
                        )
                      }) : <div style={{ color: '#999' }}>未发现明显兼容问题。</div>}
                      <Divider orientation="left">候选 OID（验证后应用）</Divider>
                      <Table<PrinterOidSuggestion> rowKey={(item) => `${item.key}-${item.oid}`}
                        size="small" pagination={false} dataSource={aiReport.oid_suggestions}
                        columns={[
                          { title: '字段', dataIndex: 'key', width: 130 },
                          { title: 'OID', dataIndex: 'oid', width: 210 },
                          { title: '建议依据', dataIndex: 'reason' },
                          { title: '置信度', dataIndex: 'confidence', width: 90,
                            render: (v: string) => <Tag color={CONFIDENCE_COLORS[v] ?? 'default'}>{v}</Tag> },
                          { title: '验证结果', dataIndex: 'verified', width: 130,
                            render: (v: boolean, r) => v ? (
                              <Tag color={r.value ? 'green' : 'orange'}>
                                {r.value ? String(r.value).slice(0, 28) : '可响应'}
                              </Tag>
                            ) : <Tag>未验证</Tag> },
                          { title: '操作', key: 'op', width: 170, render: (_v, r) => (
                            <Space size={2}>
                              <Button size="small"
                                onClick={() => { if (detail) void verifyOidSuggestion(detail, r) }}>验证</Button>
                              <Button size="small" type="primary" ghost disabled={!r.verified}
                                onClick={() => { if (detail) void applyOidSuggestion(detail, r) }}>应用覆盖</Button>
                            </Space>
                          ) },
                        ]} />
                      <Divider orientation="left">建议下一步</Divider>
                      <ol style={{ paddingLeft: 20, margin: 0 }}>
                        {aiReport.next_steps.map((step, index) => <li key={index}>{step}</li>)}
                      </ol>
                    </Card>
                  )}
                  <Alert type={diagnosisAlertType(diagnosis)} showIcon
                    message={`诊断摘要：${diagnosis.summary || '已完成'}`}
                    description={`生成时间：${diagnosis.generated_at} · 设备：${diagnosis.printer_name}`} />
                  <Divider orientation="left">问题与建议</Divider>
                  {diagnosis.findings.length ? diagnosis.findings.map((finding, index) => {
                    const meta = severityMeta(finding.severity)
                    return (
                      <Card key={`${finding.title}-${index}`} size="small" style={{ marginBottom: 8 }}>
                        <Space align="start" wrap={false}>
                          <Tag color={meta.color}>{meta.label}</Tag>
                          <div>
                            <strong>{finding.title}</strong>
                            <div style={{ color: '#555', marginTop: 4 }}>原因：{finding.cause}</div>
                            <div style={{ color: '#888' }}>证据：{finding.evidence}</div>
                            <div style={{ color: '#1677ff', marginTop: 4 }}>建议：{finding.suggestion}</div>
                          </div>
                        </Space>
                      </Card>
                    )
                  }) : <div style={{ color: '#999' }}>未发现问题。</div>}
                  <Divider orientation="left">检查明细</Divider>
                  <Collapse size="small" defaultActiveKey={diagnosis.sections.map((section) => section.key)}
                    items={diagnosis.sections.map((section) => ({
                      key: section.key,
                      label: <Space><span>{section.title}</span><Tag>{section.items.length} 项</Tag></Space>,
                      children: <Table<PrinterDiagnosisItem> rowKey="label" size="small" pagination={false}
                        dataSource={section.items} columns={diagnosisColumns} />,
                    }))} />
                </>
              ) : (
                <div style={{ color: '#999', textAlign: 'center', padding: 24 }}>
                  尚未执行诊断，点击「一键诊断」开始网络、端口与 SNMP 深采。
                </div>
              ),
            },
            {
              key: 'history', label: '故障时间线',
              children: timeline ? (
                <>
                  <Space wrap style={{ marginBottom: 12 }}>
                    <Select value={historyDays} onChange={setHistoryDays} style={{ width: 120 }}
                      options={[{ value: 7, label: '近 7 天' }, { value: 30, label: '近 30 天' }, { value: 90, label: '近 90 天' }]} />
                    <Button icon={<ReloadOutlined />} onClick={() => { if (detail) void loadDetailData(detail) }}>
                      重新统计
                    </Button>
                  </Space>
                  <Row gutter={12}>
                    <Col span={5}><Card size="small"><Statistic title="故障次数" value={timeline.stats.fault_count} valueStyle={{ color: '#ff4d4f' }} /></Card></Col>
                    <Col span={5}><Card size="small"><Statistic title="平均 MTTR" value={minuteText(timeline.stats.mttr_minutes)} /></Card></Col>
                    <Col span={5}><Card size="small"><Statistic title="可用率" value={timeline.stats.availability_percent === null ? '-' : `${timeline.stats.availability_percent}%`} /></Card></Col>
                    <Col span={5}><Card size="small"><Statistic title="故障率" value={`${timeline.stats.fault_rate_per_day} 次/天`} /></Card></Col>
                    <Col span={4}><Card size="small"><Statistic title="停机时长" value={minuteText(timeline.stats.downtime_minutes)} /></Card></Col>
                  </Row>
                  <Divider orientation="left">故障区间（{timeline.episodes.length}）</Divider>
                  <Table<PrinterFaultEpisode> rowKey={(item) => `${item.started_at}-${item.status}`}
                    size="small" pagination={false} dataSource={timeline.episodes}
                    columns={[
                      { title: '开始', dataIndex: 'started_at', width: 170 },
                      { title: '结束', dataIndex: 'ended_at', width: 120,
                        render: (v: string | null, r) => r.ongoing ? <Tag color="red">进行中</Tag> : (v ?? '-') },
                      { title: '时长', dataIndex: 'duration_minutes', width: 100,
                        render: (v: number | null) => minuteText(v) },
                      { title: '状态', dataIndex: 'status_label', width: 90,
                        render: (v: string, r) => <Tag color={STATUS_COLORS[r.status] ?? 'default'}>{v}</Tag> },
                      { title: '故障原因', dataIndex: 'reason', render: (v: string | null) => v ?? '-' },
                    ]} />
                  <Divider orientation="left">状态变化（{timeline.events.length}）</Divider>
                  <Table<PrinterStatusEvent> rowKey="id" size="small" pagination={{ pageSize: 8 }}
                    dataSource={timeline.events}
                    columns={[
                      { title: '时间', dataIndex: 'occurred_at', width: 170 },
                      { title: '状态', dataIndex: 'status_label', width: 100,
                        render: (v: string, r) => <Tag color={STATUS_COLORS[r.status] ?? 'default'}>{v}</Tag> },
                      { title: '故障原因', dataIndex: 'reason', render: (v: string | null) => v ?? '-' },
                      { title: '来源', dataIndex: 'source', width: 110,
                        render: (v: string) => eventSourceLabel(v) },
                      { title: '总印量', dataIndex: 'total_pages', width: 90 },
                    ]} />
                  <Divider orientation="left">每日趋势</Divider>
                  <Table rowKey="date" size="small" pagination={false} dataSource={timeline.stats.trend}
                    columns={[
                      { title: '日期', dataIndex: 'date', width: 120 },
                      { title: '故障次数', dataIndex: 'faults', width: 100,
                        render: (v: number) => v > 0 ? <Tag color="red">{v}</Tag> : '-' },
                      { title: '停机（分钟）', dataIndex: 'downtime_minutes', width: 190,
                        render: (v: number) => <Space>
                          <span>{v}</span>
                          <Progress percent={Math.min(100, Math.round(v / 1440 * 100))} size="small"
                            showInfo={false} style={{ width: 100 }} />
                        </Space> },
                      { title: '状态事件', dataIndex: 'events', width: 100 },
                    ]} />
                </>
              ) : (
                <div style={{ color: '#999', textAlign: 'center', padding: 24 }}>
                  暂无历史数据，刷新状态或运行自动巡检后即可查看故障趋势。
                </div>
              ),
            },
            {
              key: 'consumables', label: '耗材台账',
              children: (
                <>
                  <Table<Consumable> rowKey="id" size="small" dataSource={consumables} pagination={false}
                    columns={[
                      { title: '耗材', dataIndex: 'name' },
                      { title: '型号', dataIndex: 'model_no' },
                      { title: '容量(页)', dataIndex: 'capacity_pages', width: 90 },
                      { title: '寿命', dataIndex: 'life_percent', width: 120,
                        render: (v: number | null) => v === null ? '-' : <Progress percent={v} size="small" /> },
                      { title: '操作', key: 'op', width: 70, render: (_v, r) => (
                        <Popconfirm title="删除耗材型号？" onConfirm={async () => {
                          try { await printersApi.removeConsumable(detail.id, r.id); await loadDetailData(detail) }
                          catch (e) { message.error(apiErrorMessage(e)) }
                        }}><Button size="small" danger icon={<DeleteOutlined />} /></Popconfirm>
                      ) },
                    ]} />
                  <Divider orientation="left">新增耗材型号</Divider>
                  <Form form={consumableForm} layout="inline" onFinish={() => void saveConsumable()}>
                    <Form.Item name="name" rules={[{ required: true, message: '请输入名称' }]}>
                      <Input placeholder="如：黑色碳粉" style={{ width: 140 }} />
                    </Form.Item>
                    <Form.Item name="kind"><Input placeholder="类型 toner/drum" style={{ width: 120 }} /></Form.Item>
                    <Form.Item name="model_no"><Input placeholder="耗材型号" style={{ width: 120 }} /></Form.Item>
                    <Form.Item name="capacity_pages"><InputNumber placeholder="容量页数" style={{ width: 110 }} /></Form.Item>
                    <Button type="primary" htmlType="submit">添加</Button>
                  </Form>
                  <Divider orientation="left">登记更换</Divider>
                  <Form form={changeForm} layout="inline" onFinish={() => void saveChange()}>
                    <Form.Item name="consumable_name" rules={[{ required: true, message: '请输入耗材名称' }]}>
                      <Input placeholder="耗材名称" style={{ width: 140 }} />
                    </Form.Item>
                    <Form.Item name="pages_at_change"><InputNumber placeholder="更换时印量" style={{ width: 120 }} /></Form.Item>
                    <Form.Item name="quantity"><InputNumber min={1} defaultValue={1} style={{ width: 80 }} /></Form.Item>
                    <Form.Item name="unit_cost"><InputNumber min={0} step={0.01} placeholder="单价" style={{ width: 100 }} /></Form.Item>
                    <Form.Item name="operator"><Input placeholder="更换人" style={{ width: 100 }} /></Form.Item>
                    <Button type="primary" htmlType="submit">登记</Button>
                  </Form>
                </>
              ),
            },
            {
              key: 'cost', label: '成本统计',
              children: cost ? (
                <>
                  <Row gutter={12}>
                    <Col span={8}><Card size="small"><Statistic title="总印量" value={cost.total_pages} /></Card></Col>
                    <Col span={8}><Card size="small"><Statistic title="耗材累计成本" value={cost.consumable_cost} prefix="¥" precision={2} /></Card></Col>
                    <Col span={8}><Card size="small"><Statistic title="单页成本" value={cost.cost_per_page ?? 0} prefix="¥" precision={4} /></Card></Col>
                  </Row>
                  <Divider orientation="left">更换记录（共 {cost.change_count} 次）</Divider>
                  <Table rowKey="id" size="small" dataSource={cost.changes} pagination={false}
                    columns={[
                      { title: '耗材', dataIndex: 'consumable_name' },
                      { title: '印量', dataIndex: 'pages_at_change' },
                      { title: '数量', dataIndex: 'quantity' },
                      { title: '单价', dataIndex: 'unit_cost', render: (v: number) => `¥${v}` },
                      { title: '更换时间', dataIndex: 'changed_at' },
                      { title: '操作人', dataIndex: 'operator' },
                    ]} />
                </>
              ) : <EmptyPlaceHolder />,
            },
            {
              key: 'tests', label: '测试打印记录',
              children: (
                <Table<TestPrintRecord> rowKey="id" size="small" dataSource={tests} pagination={false}
                  columns={[
                    { title: '开始', dataIndex: 'started_at', width: 170 },
                    { title: '结果', dataIndex: 'status', width: 90, render: (v: string) => (
                      <Tag color={v === 'success' ? 'green' : v === 'failed' ? 'red' : 'blue'}>
                        {v === 'success' ? '成功' : v === 'failed' ? '失败' : '进行中'}
                      </Tag>
                    ) },
                    { title: '印量变化', key: 'pages', render: (_v, r) => `${r.pages_before} → ${r.pages_after ?? '-'}` },
                    { title: '说明', dataIndex: 'message' },
                    { title: '完成', dataIndex: 'finished_at', width: 170 },
                  ]} />
              ),
            },
          ]} />
        )}
      </Drawer>

      <Modal title={editTarget ? '编辑打印机' : '新增打印机'} open={formOpen}
        okText={editTarget ? '保存' : '添加'} cancelText="取消" confirmLoading={saving}
        onCancel={() => setFormOpen(false)} onOk={() => void savePrinter()} destroyOnHidden width={720}>
        <Form form={form} layout="vertical" initialValues={{ snmp_community: 'public', snmp_timeout: 2, print_port: 9100, enabled: true }}>
          <Row gutter={12}>
            <Col span={12}><Form.Item name="code" label="资产编号" rules={[{ required: true, message: '请输入资产编号' }]}>
              <Input placeholder="如 PRN-3F-001" /></Form.Item></Col>
            <Col span={12}><Form.Item name="name" label="打印机名称" rules={[{ required: true, message: '请输入名称' }]}>
              <Input placeholder="如 3F 前台打印机" /></Form.Item></Col>
            <Col span={8}><Form.Item name="brand" label="品牌"><Input placeholder="HP / Brother / 京瓷 / Canon" /></Form.Item></Col>
            <Col span={8}><Form.Item name="model" label="型号"><Input /></Form.Item></Col>
            <Col span={8}><Form.Item name="ip" label="固定 IP" rules={[{ required: true, message: '请输入 IP' }]}><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="location" label="位置"><Input placeholder="楼层/工位" /></Form.Item></Col>
            <Col span={12}><Form.Item name="mac" label="MAC 地址"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="snmp_community" label="SNMP Community"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="print_port" label="打印端口"><InputNumber min={1} max={65535} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={24}><Form.Item name="admin_url" label="管理后台地址"><Input placeholder="http://192.168.1.50" /></Form.Item></Col>
            <Col span={16}>
              <Form.Item name="pjl_password" label="PJL 作业密码"
                extra={editTarget
                  ? (editTarget.has_pjl_password ? '已设置密码（加密保存）；留空表示不改动，输入新值将覆盖。' : '未设置；部分机型清队列需在 PJL 指令中携带作业密码。')
                  : '可选；部分机型清队列需在 PJL 指令中携带作业密码，加密保存。'}>
                <Input.Password autoComplete="new-password" placeholder="留空表示不设置/不改动" maxLength={128} />
              </Form.Item>
            </Col>
            {editTarget?.has_pjl_password && (
              <Col span={8}>
                <Form.Item name="clear_pjl_password" label="清除已存密码" valuePropName="checked">
                  <Checkbox>清除</Checkbox>
                </Form.Item>
              </Col>
            )}
            <Col span={24}><Form.Item name="notes" label="备注"><Input.TextArea rows={2} /></Form.Item></Col>
          </Row>
        </Form>
      </Modal>

      <Modal title="设备打印队列" open={queueOpen} onCancel={() => setQueueOpen(false)}
        footer={null} width={820} destroyOnHidden>
        <Space style={{ marginBottom: 12 }}>
          <Button icon={<ReloadOutlined />} loading={queueLoading}
            onClick={() => queueTargetId && void loadQueue(queueTargetId)}>刷新</Button>
          {queue?.endpoint && <span style={{ color: '#888', fontSize: 12 }}>
            IPP 端点：{queue.endpoint}
          </span>}
        </Space>
        {queue && !queue.supported && (
          <Alert type="warning" showIcon message="无法读取设备队列"
            description={queue.message} />
        )}
        {queue?.supported && (
          <>
            <Alert type="info" showIcon style={{ marginBottom: 12 }}
              message={queue.message} description={`查询时间：${queue.queried_at}`} />
            {queue.printer && (queue.printer.printer_state_text || queue.printer.printer_name) && (
              <Space wrap style={{ marginBottom: 12 }}>
                {queue.printer.printer_name && <Tag>{queue.printer.printer_name}</Tag>}
                {queue.printer.printer_state_text && (
                  <Tag color={queue.printer.printer_state === 5 ? 'red' : queue.printer.printer_state === 4 ? 'blue' : 'green'}>
                    设备状态：{queue.printer.printer_state_text}
                  </Tag>
                )}
                {queue.printer.queued_count !== null && <Tag>排队作业：{queue.printer.queued_count}</Tag>}
                {queue.printer.accepting_jobs !== null && (
                  <Tag color={queue.printer.accepting_jobs ? 'green' : 'orange'}>
                    {queue.printer.accepting_jobs ? '接收作业' : '暂停接收'}
                  </Tag>
                )}
                {queue.printer.warnings && <Tag color="orange">告警：{queue.printer.warnings}</Tag>}
              </Space>
            )}
            <Table
              dataSource={queue.jobs}
              rowKey={(r) => r.job_id ?? `${r.name}-${r.created_at}`}
              size="small"
              pagination={{ pageSize: 10, showTotal: (t) => `共 ${t} 个作业` }}
              locale={{ emptyText: '当前没有待处理作业' }}
              columns={[
                { title: '作业 ID', dataIndex: 'job_id', width: 90, render: (v: number | null) => v ?? '-' },
                { title: '名称', dataIndex: 'name', ellipsis: true },
                {
                  title: '状态', dataIndex: 'state', width: 110,
                  render: (v: string, r) => <Tag color={r.state_code === 5 ? 'blue' : r.state_code === 3 ? 'orange' : 'default'}>{v}</Tag>,
                },
                { title: '已打印页', dataIndex: 'pages', width: 90, render: (v: number | null) => v ?? '-' },
                { title: '大小(KB)', dataIndex: 'size_kb', width: 100, render: (v: number | null) => v ?? '-' },
                { title: '提交用户', dataIndex: 'user', width: 110, render: (v: string | null) => v || '-' },
                { title: '创建时间', dataIndex: 'created_at', width: 150, render: (v: string | null) => v || '-' },
              ]}
            />
          </>
        )}
        {!queue && <div style={{ color: '#888', textAlign: 'center', padding: 24 }}>正在读取设备队列…</div>}
      </Modal>

      <Modal title="告警推送设置" open={settingOpen} okText="保存" cancelText="取消"
        onCancel={() => setSettingOpen(false)} onOk={() => void saveSetting()} destroyOnHidden>
        <Form form={settingForm} layout="vertical"
          initialValues={{ enabled: false, webhook_type: 'wecom', dedup_minutes: 30, timeout_seconds: 5, require_confirmations: 2 }}>
          <Form.Item name="enabled" label="启用告警推送">
            <Select options={[{ value: true, label: '启用' }, { value: false, label: '停用' }]} />
          </Form.Item>
          <Form.Item name="webhook_type" label="推送类型" rules={[{ required: true }]}>
            <Select options={[{ value: 'wecom', label: '企业微信机器人' }, { value: 'dingtalk', label: '钉钉机器人' }]} />
          </Form.Item>
          <Form.Item name="webhook_url" label="Webhook 地址"><Input placeholder="https://..." /></Form.Item>
          <Form.Item name="dedup_minutes" label="同一故障去重窗口（分钟）"><InputNumber min={1} max={1440} style={{ width: '100%' }} /></Form.Item>
          <Form.Item name="timeout_seconds" label="推送超时（秒）"><InputNumber min={1} max={60} style={{ width: '100%' }} /></Form.Item>
          <Form.Item name="require_confirmations" label="闪断抑制确认次数">
            <InputNumber min={1} max={5} style={{ width: '100%' }} />
          </Form.Item>
          <Alert type="info" showIcon
            message="异常需连续达到确认次数才推送；期间恢复的闪断只记录在平台内。未配置 Webhook 时不向外推送。" />
        </Form>
      </Modal>

      <Modal title={inspectionReport ? `巡检报告 #${inspectionReport.id}` : '巡检报告'}
        open={!!inspectionReport} footer={null} width={820}
        onCancel={() => setInspectionReport(null)}>
        {inspectionReport && (
          <>
            <Descriptions bordered size="small" column={3}>
              <Descriptions.Item label="触发方式">
                {inspectionReport.trigger === 'manual' ? '手动' : '定时'}
              </Descriptions.Item>
              <Descriptions.Item label="巡检设备">{inspectionReport.total} 台</Descriptions.Item>
              <Descriptions.Item label="未关闭告警">{inspectionReport.open_alerts} 条</Descriptions.Item>
              <Descriptions.Item label="开始">{inspectionReport.started_at}</Descriptions.Item>
              <Descriptions.Item label="结束">{inspectionReport.finished_at}</Descriptions.Item>
              <Descriptions.Item label="摘要" span={3}>{inspectionReport.summary ?? '-'}</Descriptions.Item>
            </Descriptions>
            <Divider orientation="left">逐台明细</Divider>
            <Table<Record<string, unknown>> rowKey={(row) => String(row.printer_id)}
              size="small" pagination={false} dataSource={inspectionReport.details}
              columns={[
                { title: '打印机', dataIndex: 'printer_name', render: (v: unknown) => String(v ?? '-') },
                { title: 'IP', dataIndex: 'ip', width: 130, render: (v: unknown) => String(v ?? '-') },
                { title: '状态', dataIndex: 'status', width: 100, render: (v: unknown) => {
                  const status = String(v ?? '')
                  return <Tag color={STATUS_COLORS[status] ?? 'default'}>{PRINTER_STATUS_LABELS[status] ?? status}</Tag>
                } },
                { title: '碳粉', dataIndex: 'toner_percent', width: 80,
                  render: (v: unknown) => v === null || v === undefined ? '-' : `${String(v)}%` },
                { title: '故障原因', dataIndex: 'reason', render: (v: unknown) => String(v ?? '-') },
                { title: '诊断摘要', dataIndex: 'diagnosis_summary', render: (v: unknown) => String(v ?? '-') },
              ]} />
          </>
        )}
      </Modal>
    </div>
  )
}

function EmptyPlaceHolder() {
  return <div style={{ color: '#999', textAlign: 'center', padding: 24 }}>暂无统计与更换记录</div>
}
