import { useCallback, useEffect, useMemo, useState } from 'react'
import type { Key } from 'react'
import {
  Alert, AutoComplete, Button, Card, Col, Empty, Form, Grid, Input, InputNumber, Modal, Popconfirm, Row, Segmented,
  Select, Space, Statistic, Switch, Table, Tag, Timeline, Tooltip, Typography, Upload, message,
} from 'antd'
import type { TableProps } from 'antd'
import type { RcFile } from 'antd/es/upload'
import {
  CheckCircleOutlined, CloudDownloadOutlined, CloudUploadOutlined, DeleteOutlined,
  EditOutlined, FileExcelOutlined, InboxOutlined, LinkOutlined, PauseCircleOutlined, PlayCircleOutlined, PlusOutlined,
  ReloadOutlined, RobotOutlined, SettingOutlined, ThunderboltOutlined, UserSwitchOutlined,
} from '@ant-design/icons'
import { ticketsApi, wecomApi } from '@/api/tickets'
import type { TicketFilters, TicketPayload } from '@/api/tickets'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import {
  TICKET_STATUS_META, TICKET_STATUS_OPTIONS, TICKET_URGENCY_META, TICKET_URGENCY_OPTIONS,
  formatTicketTime, toDateTimeInput,
} from '@/types/tickets'
import type {
  ItTicket, TicketAction, TicketAssignee, TicketComplexity, TicketUrgency,
  TicketWecomImportResult, WecomConfigOut, WecomConfigUpdate,
} from '@/types/tickets'

type ViewMode = 'list' | 'timeline'
type TicketBucket = 'active' | 'archive'

const isArchivedTicket = (ticket: ItTicket) => ticket.status === 'done' || ticket.status === 'cancelled'

function defaultWindow() {
  const start = new Date(Date.now() + 60 * 60 * 1000)
  const end = new Date(start.getTime() + 60 * 60 * 1000)
  return { start: toDateTimeInput(start.toISOString()), end: toDateTimeInput(end.toISOString()) }
}

export default function Tickets() {
  const screens = Grid.useBreakpoint()
  const isMobile = !!(screens.xs || (screens.sm && !screens.md))
  const [tickets, setTickets] = useState<ItTicket[]>([])
  const [assignees, setAssignees] = useState<TicketAssignee[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [syncBusy, setSyncBusy] = useState(false)
  const [pullBusy, setPullBusy] = useState(false)
  const [filters, setFilters] = useState<TicketFilters>({})
  const [keyword, setKeyword] = useState('')
  const [view, setView] = useState<ViewMode>('list')
  const [bucket, setBucket] = useState<TicketBucket>('active')
  const [selectedKeys, setSelectedKeys] = useState<Key[]>([])
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<ItTicket | null>(null)
  const [analyzed, setAnalyzed] = useState<ItTicket | null>(null)
  const [complexity, setComplexity] = useState<TicketComplexity | null>(null)
  const [assigning, setAssigning] = useState<ItTicket | null>(null)
  const [assignTarget, setAssignTarget] = useState<number | undefined>(undefined)
  const [wecomConfigOpen, setWecomConfigOpen] = useState(false)
  const [wecomConfig, setWecomConfig] = useState<WecomConfigOut | null>(null)
  const [wecomConfigBusy, setWecomConfigBusy] = useState(false)
  const [wecomConfigSaving, setWecomConfigSaving] = useState(false)
  const [wecomImportOpen, setWecomImportOpen] = useState(false)
  const [wecomImportBusy, setWecomImportBusy] = useState(false)
  const [wecomImportResult, setWecomImportResult] = useState<TicketWecomImportResult | null>(null)
  const [form] = Form.useForm()
  const [wecomForm] = Form.useForm<WecomConfigUpdate>()
  const user = useAuthStore((s) => s.user)
  const canConfigureWecom = !!user && (
    user.is_superuser
    || user.permissions.includes('*')
    || user.permissions.includes('system:admin')
  )
  const canWriteTickets = !!user && (
    user.is_superuser
    || user.permissions.includes('*')
    || user.permissions.includes('ticket:*')
    || user.permissions.includes('ticket:write')
  )

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [rows, users] = await Promise.all([
        ticketsApi.list(filters),
        ticketsApi.assignees(),
      ])
      setTickets(rows)
      setAssignees(users)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }, [filters])

  useEffect(() => { void load() }, [load])

  const syncWecom = async () => {
    setSyncBusy(true)
    try {
      const result = await ticketsApi.syncWecom()
      if (result.failed > 0) {
        message.warning(result.message)
      } else {
        message.success(result.message)
      }
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSyncBusy(false)
    }
  }

  const pullWecom = async () => {
    setPullBusy(true)
    try {
      const result = await ticketsApi.pullWecom()
      if (result.failed > 0 || result.conflicts > 0) {
        message.warning(result.message)
      } else {
        message.success(result.message)
      }
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setPullBusy(false)
    }
  }

  const importWecomStatuses = async (uploaded: RcFile) => {
    setWecomImportBusy(true)
    setWecomImportResult(null)
    try {
      const result = await ticketsApi.importWecomStatuses(uploaded)
      setWecomImportResult(result)
      if (result.failed > 0 || result.skipped > 0) {
        message.warning(result.message)
      } else {
        message.success(result.message)
      }
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setWecomImportBusy(false)
    }
    return false
  }

  const openWecomConfig = async () => {
    setWecomConfigOpen(true)
    setWecomConfigBusy(true)
    try {
      const config = await wecomApi.config()
      setWecomConfig(config)
      wecomForm.setFieldsValue({
        enabled: config.enabled,
        corp_id: config.corp_id ?? '',
        doc_id: config.doc_id ?? '',
        sheet_id: config.sheet_id ?? '',
        text_field: config.text_field,
        urgency_field: config.urgency_field,
        status_field: config.status_field,
        start_field: config.start_field,
        end_field: config.end_field,
        assignee_field: config.assignee_field,
        minutes_field: config.minutes_field,
        merge_group_field: config.merge_group_field,
        related_field: config.related_field,
        timeout_seconds: config.timeout_seconds,
        auto_sync_enabled: config.auto_sync_enabled,
        auto_sync_interval_minutes: config.auto_sync_interval_minutes,
        sheet_webhook: '',
        corp_secret: '',
        clear_sheet_webhook: false,
        clear_corp_secret: false,
      })
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setWecomConfigBusy(false)
    }
  }

  const saveWecomConfig = async () => {
    setWecomConfigSaving(true)
    try {
      const values = await wecomForm.validateFields()
      const payload: WecomConfigUpdate = { ...values }
      if (!payload.sheet_webhook) delete payload.sheet_webhook
      if (!payload.corp_secret) delete payload.corp_secret
      const saved = await wecomApi.saveConfig(payload)
      setWecomConfig(saved)
      wecomForm.setFieldsValue({ sheet_webhook: '', corp_secret: '', clear_sheet_webhook: false, clear_corp_secret: false })
      message.success('企微表格配置已保存')
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setWecomConfigSaving(false)
    }
  }

  const bucketTickets = useMemo(
    () => tickets.filter((ticket) => bucket === 'archive' ? isArchivedTicket(ticket) : !isArchivedTicket(ticket)),
    [tickets, bucket],
  )

  const visibleTickets = useMemo(() => {
    const text = keyword.trim().toLowerCase()
    if (!text) return bucketTickets
    return bucketTickets.filter((ticket) =>
      `${ticket.code} ${ticket.title} ${ticket.requester ?? ''} ${ticket.assigned_to_name ?? ''}`
        .toLowerCase().includes(text))
  }, [bucketTickets, keyword])

  useEffect(() => {
    const ids = new Set(visibleTickets.map((ticket) => ticket.id))
    setSelectedKeys((prev) => {
      const next = prev.filter((key) => ids.has(Number(key)))
      return next.length === prev.length ? prev : next
    })
  }, [visibleTickets])

  const stats = useMemo(() => ({
    total: bucketTickets.length,
    pending: bucketTickets.filter((t) => t.status === 'pending').length,
    active: bucketTickets.filter((t) => t.status === 'assigned' || t.status === 'in_progress').length,
    done: bucketTickets.filter((t) => t.status === 'done').length,
    cancelled: bucketTickets.filter((t) => t.status === 'cancelled').length,
    suspended: bucketTickets.filter((t) => t.status === 'suspended').length,
    urgent: bucketTickets.filter((t) => t.urgency === 'high' || t.urgency === 'critical').length,
    grouped: bucketTickets.filter((t) => t.merge_group).length,
  }), [bucketTickets])

  const archivedCount = useMemo(() => tickets.filter(isArchivedTicket).length, [tickets])

  const statusOptions = useMemo(
    () => TICKET_STATUS_OPTIONS.filter((option) => bucket === 'archive'
      ? option.value === 'done' || option.value === 'cancelled'
      : option.value !== 'done' && option.value !== 'cancelled'),
    [bucket],
  )

  const switchBucket = (value: TicketBucket) => {
    setBucket(value)
    setFilters((prev) => ({ ...prev, status: undefined }))
    setSelectedKeys([])
  }

  const timelineGroups = useMemo(() => {
    const map = new Map<string, ItTicket[]>()
    visibleTickets.forEach((ticket) => {
      const date = ticket.start_at.slice(0, 10)
      map.set(date, [...(map.get(date) ?? []), ticket])
    })
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b))
  }, [visibleTickets])

  const openForm = (ticket?: ItTicket) => {
    setEditing(ticket ?? null)
    setFormOpen(true)
  }

  useEffect(() => {
    if (!formOpen) return
    if (editing) {
      form.setFieldsValue({
        title: editing.title,
        description: editing.description ?? '',
        requester: editing.requester ?? '',
        urgency: editing.urgency,
        status: editing.status,
        start_at: toDateTimeInput(editing.start_at),
        end_at: toDateTimeInput(editing.end_at),
        estimated_minutes: editing.estimated_minutes,
        merge_group: editing.merge_group ?? '',
        related_ticket_ids: editing.related_ticket_ids ?? [],
      })
    } else {
      form.resetFields()
      const { start, end } = defaultWindow()
      form.setFieldsValue({
        urgency: 'medium', start_at: start, end_at: end, estimated_minutes: 60,
        related_ticket_ids: [],
      })
    }
  }, [formOpen, editing, form])

  const validateEnd = (_: unknown, value: string) => {
    const start = form.getFieldValue('start_at')
    if (!start || !value) return Promise.resolve()
    return new Date(value) > new Date(start)
      ? Promise.resolve()
      : Promise.reject(new Error('结束时间必须晚于开始时间'))
  }

  const submitForm = async () => {
    const values = await form.validateFields()
    const payload: TicketPayload = {
      title: values.title,
      description: values.description?.trim() ? values.description : null,
      requester: values.requester?.trim() ? values.requester : null,
      urgency: values.urgency as TicketUrgency,
      start_at: new Date(values.start_at).toISOString(),
      end_at: new Date(values.end_at).toISOString(),
      estimated_minutes: values.estimated_minutes ?? 60,
      merge_group: values.merge_group?.trim() ? values.merge_group.trim() : null,
      related_ticket_ids: values.related_ticket_ids ?? [],
    }
    setBusy(true)
    try {
      if (editing) {
        await ticketsApi.update(editing.id, {
          ...payload,
          ...(values.status ? { status: values.status } : {}),
        })
        message.success('工单已更新')
      } else {
        await ticketsApi.create(payload)
        message.success('工单已创建')
      }
      setFormOpen(false)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const runBusy = async (action: () => Promise<unknown>, success: string) => {
    setBusy(true)
    try {
      await action()
      message.success(success)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const openAssign = (ticket: ItTicket) => {
    setAssignTarget(ticket.assigned_to_id ?? undefined)
    setAssigning(ticket)
  }

  const submitAssign = async () => {
    if (!assigning) return
    if (assignTarget == null) {
      message.warning('请选择要指派的工程师')
      return
    }
    setBusy(true)
    try {
      const result = await ticketsApi.assign(assigning.id, assignTarget)
      if (result.queued) {
        message.warning(result.reason)
      } else {
        message.success(result.reason)
      }
      setAssigning(null)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const analyze = async (ticket: ItTicket) => {
    setBusy(true)
    try {
      const result = await ticketsApi.analyze(ticket.id)
      setAnalyzed(ticket)
      setComplexity(result)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const applyActions = async (actions: TicketAction[]) => {
    if (!analyzed || actions.length === 0) return
    setBusy(true)
    try {
      const result = await ticketsApi.applyAnalysis(analyzed.id, actions)
      message.success(result.applied.length ? `已应用：${result.applied.join('、')}` : '没有可应用的建议')
      setComplexity(null)
      setAnalyzed(null)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const relatedCodes = (ticket: ItTicket) => {
    const ids = new Set(ticket.related_ticket_ids ?? [])
    return tickets.filter((item) => ids.has(item.id)).map((item) => item.code)
  }

  const ticketOptions = tickets
    .filter((item) => item.id !== editing?.id)
    .map((item) => ({ value: item.id, label: `${item.code} · ${item.title}` }))
  const groupOptions = Array.from(new Set(
    tickets.map((item) => item.merge_group).filter((value): value is string => !!value),
  )).map((value) => ({ value }))

  const setQuickWindow = (days: number, hours: number) => {
    const start = new Date()
    start.setDate(start.getDate() + days)
    start.setHours(9, 0, 0, 0)
    form.setFieldsValue({
      start_at: toDateTimeInput(start.toISOString()),
      end_at: toDateTimeInput(new Date(start.getTime() + hours * 60 * 60 * 1000).toISOString()),
    })
  }

  const renderActions = (ticket: ItTicket, compact: boolean) => {
    if (isArchivedTicket(ticket)) {
      return (
        <Space size={4} wrap>
          <Button size="small" icon={<EditOutlined />} onClick={() => openForm(ticket)}>
            {compact ? '编辑' : null}
          </Button>
          <Popconfirm title="删除该工单？" onConfirm={() => void runBusy(() => ticketsApi.remove(ticket.id), '工单已删除')}>
            <Button size="small" danger icon={<DeleteOutlined />}>{compact ? '删除' : null}</Button>
          </Popconfirm>
        </Space>
      )
    }
    return (
      <Space size={4} wrap>
        <Tooltip key="assign-tip" title="按空闲度与权重智能派单">
          <Button key="assign" size="small" icon={<ThunderboltOutlined />}
            disabled={busy || ticket.status === 'suspended'}
            onClick={() => void runBusy(() => ticketsApi.assign(ticket.id), '已智能派单')}>派单</Button>
        </Tooltip>
        <Tooltip key="assign-manual-tip" title="指定在职工程师；冲突时自动排入其队列顺延">
          <Button key="assign-manual" size="small" icon={<UserSwitchOutlined />}
            disabled={busy || ticket.status === 'suspended'}
            onClick={() => openAssign(ticket)}>指派</Button>
        </Tooltip>
        <Button key="analyze" size="small" icon={<RobotOutlined />} loading={busy && analyzed?.id === ticket.id}
          onClick={() => void analyze(ticket)}>AI 分析</Button>
        {ticket.merge_group ? (
          <Button key="unaggregate" size="small" disabled={busy} onClick={() => void runBusy(() => ticketsApi.unaggregate(ticket.id), '已取消并行组')}>
            取消聚合
          </Button>
        ) : null}
        {ticket.status === 'suspended' ? (
          <Button key="resume" size="small" icon={<PlayCircleOutlined />} disabled={busy}
            onClick={() => void runBusy(() => ticketsApi.resume(ticket.id), '工单已恢复')}>恢复</Button>
        ) : (
          <Tooltip key="suspend-tip" title="挂起后不占用执行人时间窗，无需与其他工单聚合">
            <Button key="suspend" size="small" icon={<PauseCircleOutlined />}
              disabled={busy}
              onClick={() => void runBusy(() => ticketsApi.suspend(ticket.id), '工单已挂起')}>挂起</Button>
          </Tooltip>
        )}
        <Button key="complete" size="small" icon={<CheckCircleOutlined />}
          disabled={busy || ticket.status === 'suspended'}
          onClick={() => void runBusy(() => ticketsApi.complete(ticket.id), '工单已完成')}>完成</Button>
        <Button key="edit" size="small" icon={<EditOutlined />} onClick={() => openForm(ticket)}>
          {compact ? '编辑' : null}
        </Button>
        <Popconfirm key="delete" title="删除该工单？" onConfirm={() => void runBusy(() => ticketsApi.remove(ticket.id), '工单已删除')}>
          <Button size="small" danger icon={<DeleteOutlined />}>{compact ? '删除' : null}</Button>
        </Popconfirm>
      </Space>
    )
  }

  const columns: TableProps<ItTicket>['columns'] = [
    {
      title: '工单', dataIndex: 'title', ellipsis: true,
      render: (_: string, ticket) => (
        <div>
          <Typography.Text key="title" strong>{ticket.title}</Typography.Text>
          <div key="code" style={{ fontSize: 12, color: '#888' }}>{ticket.code}</div>
        </div>
      ),
    },
    {
      title: '紧急度', dataIndex: 'urgency', width: 90,
      render: (value: TicketUrgency) => (
        <Tag color={TICKET_URGENCY_META[value]?.color}>{TICKET_URGENCY_META[value]?.label ?? value}</Tag>
      ),
    },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (value: ItTicket['status']) => (
        <Tag color={TICKET_STATUS_META[value]?.color}>{TICKET_STATUS_META[value]?.label ?? value}</Tag>
      ),
    },
    {
      title: '计划执行时间', width: 190,
      render: (_: unknown, ticket) => (
        <span style={{ fontSize: 12 }}>
          {formatTicketTime(ticket.start_at)} → {formatTicketTime(ticket.end_at)}
        </span>
      ),
    },
    {
      title: '执行人', dataIndex: 'assigned_to_name', width: 110,
      render: (value: string | null) => value ?? <Tag>待派单</Tag>,
    },
    {
      title: '预估', dataIndex: 'estimated_minutes', width: 90,
      render: (value: number) => `${value} 分钟`,
    },
    {
      title: '并行组', dataIndex: 'merge_group', width: 120,
      render: (value: string | null) => value ? <Tag key="group" color="purple">{value}</Tag> : '-',
    },
    {
      title: '关联工单', width: 120,
      render: (_: unknown, ticket) => {
        const codes = relatedCodes(ticket)
        return codes.length ? codes.map((code) => <Tag key={code} color="cyan">{code}</Tag>) : '-'
      },
    },
    {
      title: '操作', width: 470, fixed: 'right',
      render: (_: unknown, ticket) => renderActions(ticket, false),
    },
  ]

  const renderTicketCard = (ticket: ItTicket) => (
    <Card key={ticket.id} size="small" className="task-mobile-card" style={{ marginBottom: 10 }}>
      <div key="head" style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
        <div key="title-block" style={{ minWidth: 0 }}>
          <Typography.Text key="title" strong>{ticket.title}</Typography.Text>
          <div key="code" style={{ fontSize: 12, color: '#888' }}>{ticket.code}</div>
        </div>
        <Space key="card-tags" direction="vertical" size={2} style={{ flexShrink: 0 }}>
          <Tag key="urgency" color={TICKET_URGENCY_META[ticket.urgency]?.color}>{TICKET_URGENCY_META[ticket.urgency]?.label}</Tag>
          <Tag key="status" color={TICKET_STATUS_META[ticket.status]?.color}>{TICKET_STATUS_META[ticket.status]?.label}</Tag>
        </Space>
      </div>
      <div key="window" style={{ fontSize: 12, color: '#555', marginTop: 8 }}>
        {formatTicketTime(ticket.start_at)} → {formatTicketTime(ticket.end_at)}
      </div>
      <div key="assignee" style={{ fontSize: 12, color: '#888', marginTop: 4 }}>
        执行人：{ticket.assigned_to_name ?? '待派单'} · 预估 {ticket.estimated_minutes} 分钟
        {ticket.merge_group ? ` · 并行组 ${ticket.merge_group}` : ''}
        {relatedCodes(ticket).length ? ` · 关联 ${relatedCodes(ticket).join('、')}` : ''}
      </div>
      <div key="actions" style={{ marginTop: 10 }}>{renderActions(ticket, true)}</div>
    </Card>
  )

  return (
    <div>
      <Card
        key="main-card"
        title="IT 工单"
        extra={
          <Space wrap size={isMobile ? 4 : 8}>
            <Button key="refresh" icon={<ReloadOutlined />} loading={loading} onClick={() => void load()}>刷新</Button>
            <Button key="wecom" icon={<CloudUploadOutlined />} loading={syncBusy} onClick={() => void syncWecom()}>
              {isMobile ? '推企微' : '推送企微表格'}
            </Button>
            <Button key="wecom-pull" icon={<CloudDownloadOutlined />} loading={pullBusy} onClick={() => void pullWecom()}>
              {isMobile ? '拉企微' : '从企微拉取'}
            </Button>
            {canWriteTickets ? (
              <Button key="wecom-import" icon={<FileExcelOutlined />} onClick={() => {
                setWecomImportResult(null)
                setWecomImportOpen(true)
              }}>
                {isMobile ? '导状态' : '导入企微表格'}
              </Button>
            ) : null}
            {canConfigureWecom ? (
              <Button key="wecom-config" icon={<SettingOutlined />} onClick={() => void openWecomConfig()}>
                {isMobile ? '企微设置' : '企微表格设置'}
              </Button>
            ) : null}
            <Button key="create" type="primary" icon={<PlusOutlined />} onClick={() => openForm()}>新建工单</Button>
          </Space>
        }
      >
        {bucket === 'active' ? (
          <Alert
            key="hint"
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="手动指派可指定任意在职工程师：若与其已有工单时间重叠，工单会自动排入该工程师队列并顺延执行（保持原时长）；空闲工程师按原时间窗执行。智能派单仍会跳过时间冲突人员；确需同时处理可聚合为并行组，暂不执行则可挂起（挂起工单不占用时间窗）。已完成与已取消工单会自动移入「已完成归档」。"
          />
        ) : null}

        <Row key="stats" gutter={[8, 8]} style={{ marginBottom: 12 }}>
          {bucket === 'archive' ? (
            <>
              <Col key="archived" xs={12} md={8}><Card size="small"><Statistic title="归档工单" value={stats.total} /></Card></Col>
              <Col key="done" xs={12} md={8}><Card size="small"><Statistic title="已完成" value={stats.done} /></Card></Col>
              <Col key="cancelled" xs={12} md={8}><Card size="small"><Statistic title="已取消" value={stats.cancelled} /></Card></Col>
            </>
          ) : (
            <>
              <Col key="total" xs={12} md={4}><Card size="small"><Statistic title="在办工单" value={stats.total} /></Card></Col>
              <Col key="pending" xs={12} md={4}><Card size="small"><Statistic title="待派单" value={stats.pending} /></Card></Col>
              <Col key="active" xs={12} md={4}><Card size="small"><Statistic title="处理中" value={stats.active} /></Card></Col>
              <Col key="urgent" xs={12} md={4}><Card size="small"><Statistic title="高紧急" value={stats.urgent} valueStyle={{ color: stats.urgent ? '#cf1322' : undefined }} /></Card></Col>
              <Col key="suspended" xs={12} md={4}><Card size="small"><Statistic title="已挂起" value={stats.suspended} /></Card></Col>
              <Col key="grouped" xs={12} md={4}><Card size="small"><Statistic title="并行组" value={stats.grouped} /></Card></Col>
              <Col key="done-link" xs={12} md={4}>
                <Card size="small" hoverable onClick={() => switchBucket('archive')}>
                  <Statistic title="已完成归档" value={archivedCount} valueStyle={{ color: '#1677ff' }} />
                </Card>
              </Col>
            </>
          )}
        </Row>

        {bucket === 'active' ? (
          <Card key="assignees" size="small" title="人员负载与权重" style={{ marginBottom: 16 }}>
            {assignees.length === 0 ? (
              <Empty description="暂无可执行人员" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <Space size={8} wrap>
                {assignees.map((person) => (
                  <Tag key={person.id} color={person.weight >= 80 ? 'green' : person.weight >= 50 ? 'blue' : 'default'}>
                    {person.display_name || person.username} · 权重 {person.weight.toFixed(1)} · 活跃 {person.active_ticket_count} · 均时 {Math.round(person.avg_minutes)} 分钟
                  </Tag>
                ))}
              </Space>
            )}
          </Card>
        ) : null}

        <Space key="filters" direction="vertical" style={{ width: '100%' }} size={12}>
          <Segmented
            key="bucket-switch"
            value={bucket}
            onChange={(value) => switchBucket(value as TicketBucket)}
            options={[
              { value: 'active', label: '在办工单' },
              { value: 'archive', label: '已完成归档' },
            ]}
          />
          <Row key="filter-row" gutter={[8, 8]}>
            <Col key="keyword" xs={24} sm={12} md={8}>
              <Input.Search placeholder="搜索工单编号 / 标题 / 执行人" value={keyword}
                onChange={(event) => setKeyword(event.target.value)} allowClear />
            </Col>
            <Col key="status" xs={12} sm={6} md={4}>
              <Select allowClear placeholder="状态" style={{ width: '100%' }}
                value={filters.status} options={statusOptions}
                onChange={(value) => setFilters((prev) => ({ ...prev, status: value }))} />
            </Col>
            <Col key="urgency" xs={12} sm={6} md={4}>
              <Select allowClear placeholder="紧急度" style={{ width: '100%' }}
                value={filters.urgency} options={TICKET_URGENCY_OPTIONS}
                onChange={(value) => setFilters((prev) => ({ ...prev, urgency: value }))} />
            </Col>
            <Col key="actions" xs={24} md={8}>
              <Space wrap>
                {bucket === 'active' ? (
                  <>
                    <Button key="batch-assign" icon={<ThunderboltOutlined />} loading={busy} onClick={() => void runBusy(() => ticketsApi.batchAssign(), '批量智能派单完成')}>
                      批量智能派单
                    </Button>
                    <Button key="aggregate" disabled={selectedKeys.length < 2 || busy} onClick={() => void runBusy(
                      () => ticketsApi.aggregate(selectedKeys.map(Number)),
                      '所选工单已聚合为同一并行组',
                    )}>
                      聚合所选（{selectedKeys.length}）
                    </Button>
                  </>
                ) : null}
                <Segmented key="view-switch" value={view} onChange={(value) => setView(value as ViewMode)}
                  options={[{ value: 'list', label: '列表' }, { value: 'timeline', label: '时间线' }]} />
              </Space>
            </Col>
          </Row>

          {view === 'timeline' ? (
            timelineGroups.length ? (
              <Row key="timeline" gutter={[12, 12]}>
              {timelineGroups.map(([date, items]) => (
                <Col xs={24} lg={12} key={date}>
                  <Card size="small" title={date}>
                    <Timeline items={items.map((ticket) => ({
                      key: ticket.id,
                      color: ticket.status === 'suspended' ? 'gray'
                        : ticket.urgency === 'critical' ? 'red' : ticket.urgency === 'high' ? 'orange' : 'blue',
                      children: (
                        <div>
                          <Space key="timeline-tags" size={6} wrap>
                            <Typography.Text key="title" strong>{ticket.title}</Typography.Text>
                            <Tag key="status" color={TICKET_STATUS_META[ticket.status]?.color}>{TICKET_STATUS_META[ticket.status]?.label}</Tag>
                            {ticket.merge_group ? <Tag key="group" color="purple">{ticket.merge_group}</Tag> : null}
                          </Space>
                          <div style={{ fontSize: 12, color: '#888', marginTop: 4 }}>
                            {formatTicketTime(ticket.start_at)} → {formatTicketTime(ticket.end_at)} · {ticket.assigned_to_name ?? '待派单'}
                          </div>
                        </div>
                      ),
                    }))} />
                  </Card>
                </Col>
              ))}
              </Row>
            ) : (
              <Empty key="timeline-empty" description={bucket === 'archive' ? '暂无归档工单' : '暂无在办工单'} image={Empty.PRESENTED_IMAGE_SIMPLE} />
            )
          ) : isMobile ? (
            visibleTickets.length ? (
              <div key="mobile-cards">{visibleTickets.map(renderTicketCard)}</div>
            ) : (
              <Empty key="mobile-empty" description={bucket === 'archive' ? '暂无归档工单' : '暂无在办工单'} image={Empty.PRESENTED_IMAGE_SIMPLE} />
            )
          ) : (
            <Table<ItTicket>
              key="table"
              rowKey="id"
              size="small"
              loading={loading}
              dataSource={visibleTickets}
              columns={columns}
              scroll={{ x: 1180 }}
              pagination={{ pageSize: 20, showSizeChanger: true }}
              rowSelection={{ selectedRowKeys: selectedKeys, onChange: setSelectedKeys }}
              locale={{ emptyText: <Empty description={bucket === 'archive' ? '暂无归档工单' : '暂无在办工单'} image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
            />
          )}
        </Space>
      </Card>

      <Modal
        key="assign-modal"
        title={`指派工单 ${assigning?.code ?? ''}`}
        open={!!assigning}
        onCancel={() => setAssigning(null)}
        onOk={() => void submitAssign()}
        confirmLoading={busy}
        okText="确认指派"
        cancelText="取消"
        width={isMobile ? 'calc(100vw - 16px)' : 480}
        destroyOnHidden
      >
        <Space key="assign-content" direction="vertical" style={{ width: '100%' }} size={12}>
          <Typography.Text key="assign-hint" type="secondary">
            可指派给任意在职工程师。若该工程师已有工单，本工单会排入其队列，时间冲突时自动顺延并保持原时长。
          </Typography.Text>
          <Select
            style={{ width: '100%' }}
            placeholder="选择工程师"
            value={assignTarget}
            onChange={setAssignTarget}
            showSearch
            optionFilterProp="label"
            options={assignees.map((person) => ({
              value: person.id,
              label: `${person.display_name}（活跃 ${person.active_ticket_count} 个）`,
            }))}
          />
          {assigning ? (
            <Typography.Text key="assign-window" type="secondary">
              当前时间窗：{formatTicketTime(assigning.start_at)} → {formatTicketTime(assigning.end_at)}
            </Typography.Text>
          ) : null}
        </Space>
      </Modal>

      <Modal
        key="form-modal"
        title={editing ? `编辑工单 ${editing.code}` : '新建工单'}
        open={formOpen}
        onCancel={() => setFormOpen(false)}
        onOk={() => void submitForm()}
        confirmLoading={busy}
        okText="保存"
        cancelText="取消"
        width={isMobile ? 'calc(100vw - 16px)' : 680}
        style={isMobile ? { top: 16, maxWidth: '100vw' } : undefined}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" className={isMobile ? 'task-mobile-form' : undefined}>
          <Form.Item key="title" name="title" label="工单标题" rules={[{ required: true, message: '请输入工单标题' }]}>
            <Input placeholder="例如：核心交换机端口故障排查" />
          </Form.Item>
          <Form.Item key="description" name="description" label="处理说明">
            <Input.TextArea rows={3} placeholder="现象、影响范围、处理要点" />
          </Form.Item>
          <Form.Item key="requester" name="requester" label="报单人 / 来源">
            <Input placeholder="例如：监控告警 / 用户报修" />
          </Form.Item>
          <Form.Item key="urgency" name="urgency" label="紧急程度" rules={[{ required: true }]}>
            <Select options={TICKET_URGENCY_OPTIONS} />
          </Form.Item>
          {editing ? (
            <Form.Item key="status" name="status" label="状态">
              <Select options={TICKET_STATUS_OPTIONS} />
            </Form.Item>
          ) : null}
          <Form.Item key="quick" label="快捷排期">
            <Space wrap>
              <Button key="today" size="small" onClick={() => setQuickWindow(0, 2)}>今天 2 小时</Button>
              <Button key="tomorrow" size="small" onClick={() => setQuickWindow(1, 2)}>明天 2 小时</Button>
              <Button key="next-week" size="small" onClick={() => setQuickWindow(7, 4)}>下周 4 小时</Button>
            </Space>
          </Form.Item>
          <Row key="window-row" gutter={16}>
            <Col key="start" xs={24} sm={12}>
              <Form.Item key="start_at" name="start_at" label="开始时间" rules={[{ required: true, message: '请选择开始时间' }]}>
                <Input type="datetime-local" />
              </Form.Item>
            </Col>
            <Col key="end" xs={24} sm={12}>
              <Form.Item key="end_at" name="end_at" label="结束时间" rules={[
                { required: true, message: '请选择结束时间' },
                { validator: validateEnd },
              ]}>
                <Input type="datetime-local" />
              </Form.Item>
            </Col>
          </Row>
          <Row key="estimate-row" gutter={16}>
            <Col key="estimated" xs={24} sm={12}>
              <Form.Item key="estimated_minutes" name="estimated_minutes" label="预估耗时（分钟）" rules={[{ required: true }]}>
                <InputNumber min={1} max={10080} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col key="group" xs={24} sm={12}>
              <Form.Item key="merge_group" name="merge_group" label="并行组（可选）" extra="可输入已有并行组，或填写新组名">
                <AutoComplete options={groupOptions} placeholder="例如：AGG-20261205-01" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item key="related" name="related_ticket_ids" label="关联工单" extra="选择需要一起跟踪或存在依赖的工单，创建后可在列表查看">
            <Select mode="multiple" allowClear showSearch optionFilterProp="label"
              placeholder="按工单编号或标题搜索" options={ticketOptions} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        key="ai-modal"
        title={`AI 复杂度分析 · ${analyzed?.code ?? ''}`}
        open={!!complexity}
        onCancel={() => { setComplexity(null); setAnalyzed(null) }}
        footer={null}
        width={isMobile ? 'calc(100vw - 16px)' : 560}
      >
        {complexity ? (
          <Space key="ai-content" direction="vertical" style={{ width: '100%' }} size={12}>
            <Space key="ai-meta">
              <Tag key="level" color={TICKET_URGENCY_META[complexity.level]?.color}>
                {TICKET_URGENCY_META[complexity.level]?.label ?? complexity.level}
              </Tag>
              <Typography.Text key="score">复杂度评分：{complexity.score}/100</Typography.Text>
              <Tag key="source">{complexity.source === 'ai' ? 'AI 分析' : '规则兜底'}</Tag>
            </Space>
            <div key="factors">
              <Typography.Text key="factors-title" strong>判断依据</Typography.Text>
              <ul>{complexity.factors.map((factor) => <li key={factor}>{factor}</li>)}</ul>
            </div>
            <Alert key="suggestion" type="info" showIcon message="处理建议" description={complexity.suggestion} />
            {complexity.actions?.length ? (
              <div key="actions">
                <Typography.Text key="actions-title" strong>可执行联动</Typography.Text>
                <Space key="action-buttons" wrap style={{ marginTop: 8 }}>
                  {complexity.actions.map((action, index) => (
                    <Tooltip key={`${action.type}-${index}`} title={action.reason || action.label}>
                      <Button size="small" disabled={busy} onClick={() => void applyActions([action])}>
                        {action.label}
                      </Button>
                    </Tooltip>
                  ))}
                  <Button key="apply-all" type="primary" size="small" icon={<LinkOutlined />} disabled={busy}
                    onClick={() => void applyActions(complexity.actions)}>一键应用全部</Button>
                </Space>
                <div key="action-note" style={{ fontSize: 12, color: '#888', marginTop: 6 }}>
                  应用后会直接修改当前工单的字段与关联关系；挂起工单不再占用执行人时间窗。
                </div>
              </div>
            ) : null}
          </Space>
        ) : null}
      </Modal>

      <Modal
        key="wecom-config-modal"
        title="企微智能表格设置"
        open={wecomConfigOpen}
        onCancel={() => setWecomConfigOpen(false)}
        onOk={() => void saveWecomConfig()}
        confirmLoading={wecomConfigSaving}
        okText="保存"
        cancelText="取消"
        width={isMobile ? 'calc(100vw - 16px)' : 760}
        style={isMobile ? { top: 16, maxWidth: '100vw' } : undefined}
        destroyOnHidden
      >
        <Alert
          key="wecom-config-status"
          type={wecomConfig?.configured ? 'success' : 'info'}
          showIcon
          style={{ marginBottom: 16 }}
          message={wecomConfig?.configured ? '企微表格读写配置已就绪' : '当前仅具备部分企微配置'}
          description={
            wecomConfig
              ? `Webhook ${wecomConfig.has_sheet_webhook ? '已配置' : '未配置'} · 读取凭据 ${wecomConfig.has_corp_secret ? '已配置' : '未配置'}；密钥输入框留空表示保持原值。` +
                ` 定时自动推送：${wecomConfig.auto_sync_enabled ? `每 ${wecomConfig.auto_sync_interval_minutes} 分钟` : '已关闭'}` +
                (wecomConfig.last_auto_sync_at
                  ? `；最近一次：${new Date(wecomConfig.last_auto_sync_at).toLocaleString('zh-CN')}${wecomConfig.last_auto_sync_message ? `（${wecomConfig.last_auto_sync_message}）` : ''}`
                  : '')
              : '正在读取配置…'
          }
        />
        <Form form={wecomForm} layout="vertical" disabled={wecomConfigBusy || wecomConfigSaving}>
          <Form.Item key="enabled" name="enabled" label="启用企微同步" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Row key="auto-sync" gutter={16}>
            <Col key="auto-sync-enabled" xs={24} sm={12}>
              <Form.Item key="auto_sync_enabled" name="auto_sync_enabled" label="定时自动推送企微" valuePropName="checked"
                extra="开启后后台按间隔自动增量推送工单到企微智能表格">
                <Switch />
              </Form.Item>
            </Col>
            <Col key="auto-sync-interval" xs={24} sm={12}>
              <Form.Item key="auto_sync_interval_minutes" name="auto_sync_interval_minutes" label="自动推送间隔（分钟）">
                <InputNumber min={1} max={1440} precision={0} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item key="sheet-webhook" name="sheet_webhook" label="智能表格 Webhook"
            extra="用于出站推送。留空保持原值；不要暴露到公网。">
            <Input.Password placeholder={wecomConfig?.has_sheet_webhook ? '已配置，留空保持不变' : 'https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/webhook?key=...'} />
          </Form.Item>
          <Form.Item key="clear-sheet-webhook" name="clear_sheet_webhook" label="清除已保存 Webhook" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item key="corp-id" name="corp_id" label="企业 ID（CorpID）">
            <Input placeholder="用于读取表格记录" />
          </Form.Item>
          <Form.Item key="corp-secret" name="corp_secret" label="应用 Secret"
            extra="用于读取表格记录。留空保持原值。">
            <Input.Password placeholder={wecomConfig?.has_corp_secret ? '已配置，留空保持不变' : '企业微信自建应用 Secret'} />
          </Form.Item>
          <Form.Item key="clear-corp-secret" name="clear_corp_secret" label="清除已保存 Secret" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Row key="doc-ids" gutter={16}>
            <Col key="doc-id" xs={24} sm={12}>
              <Form.Item key="doc_id" name="doc_id" label="文档 ID（docid）">
                <Input placeholder="企微智能表格文档 ID" />
              </Form.Item>
            </Col>
            <Col key="sheet-id" xs={24} sm={12}>
              <Form.Item key="sheet_id" name="sheet_id" label="工作表 ID（sheet_id）">
                <Input placeholder="企微智能表格工作表 ID" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item key="timeout-seconds" name="timeout_seconds" label="请求超时（秒）">
            <InputNumber min={5} max={120} style={{ width: '100%' }} />
          </Form.Item>
          <Typography.Text strong>九列表格字段 ID</Typography.Text>
          <Row key="field-ids-a" gutter={16}>
            <Col key="text-field" xs={24} sm={12}>
              <Form.Item key="text_field" name="text_field" label="文本（编号｜标题 / 报障人 / 描述）">
                <Input />
              </Form.Item>
            </Col>
            <Col key="urgency-field" xs={24} sm={12}>
              <Form.Item key="urgency_field" name="urgency_field" label="紧急程度">
                <Input />
              </Form.Item>
            </Col>
          </Row>
          <Row key="field-ids-b" gutter={16}>
            <Col key="status-field" xs={24} sm={12}>
              <Form.Item key="status_field" name="status_field" label="状态">
                <Input />
              </Form.Item>
            </Col>
            <Col key="start-field" xs={24} sm={12}>
              <Form.Item key="start_field" name="start_field" label="计划起始时间">
                <Input />
              </Form.Item>
            </Col>
          </Row>
          <Row key="field-ids-c" gutter={16}>
            <Col key="end-field" xs={24} sm={12}>
              <Form.Item key="end_field" name="end_field" label="计划结束时间">
                <Input />
              </Form.Item>
            </Col>
            <Col key="assignee-field" xs={24} sm={12}>
              <Form.Item key="assignee_field" name="assignee_field" label="执行人">
                <Input />
              </Form.Item>
            </Col>
          </Row>
          <Row key="field-ids-d" gutter={16}>
            <Col key="minutes-field" xs={24} sm={12}>
              <Form.Item key="minutes_field" name="minutes_field" label="预估时间（分钟）">
                <Input />
              </Form.Item>
            </Col>
            <Col key="merge-group-field" xs={24} sm={12}>
              <Form.Item key="merge_group_field" name="merge_group_field" label="并行组">
                <Input />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item key="related-field" name="related_field" label="并行工单">
            <Input />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        key="wecom-import-modal"
        title="导入企微表格状态"
        open={wecomImportOpen}
        onCancel={() => setWecomImportOpen(false)}
        footer={null}
        width={isMobile ? 'calc(100vw - 16px)' : 560}
        style={isMobile ? { top: 16, maxWidth: '100vw' } : undefined}
        destroyOnHidden
      >
        <Space direction="vertical" style={{ width: '100%' }} size={12}>
          <Alert
            type="info"
            showIcon
            message="导出企微智能表格后直接上传，平台按工单编号匹配并仅更新状态。"
            description="支持 .xlsx / .csv；表头可用「文本 / 工单编号」和「状态」，也兼容字段 ID f04Gwj / fQMc5。"
          />
          <Upload.Dragger
            accept=".xlsx,.csv"
            maxCount={1}
            disabled={wecomImportBusy}
            beforeUpload={(file) => {
              void importWecomStatuses(file as RcFile)
              return false
            }}
          >
            <p className="ant-upload-drag-icon"><InboxOutlined /></p>
            <p className="ant-upload-text">点击选择或拖拽企微导出文件到此处</p>
            <p className="ant-upload-hint">单次最多 5000 行、10MB；不会修改标题、时间、执行人等其他字段</p>
          </Upload.Dragger>
          {wecomImportResult ? (
            <Alert
              type={wecomImportResult.failed > 0 || wecomImportResult.skipped > 0 ? 'warning' : 'success'}
              showIcon
              message={wecomImportResult.message}
              description={
                <Space direction="vertical" size={4} style={{ width: '100%' }}>
                  <Space wrap size={8}>
                    <Tag color="blue">更新 {wecomImportResult.updated}</Tag>
                    <Tag>未变化 {wecomImportResult.unchanged}</Tag>
                    <Tag color="orange">跳过 {wecomImportResult.skipped}</Tag>
                    <Tag color="red">失败 {wecomImportResult.failed}</Tag>
                  </Space>
                  {wecomImportResult.errors.length ? (
                    <ul style={{ margin: 0, paddingLeft: 18 }}>
                      {wecomImportResult.errors.slice(0, 10).map((error) => <li key={error}>{error}</li>)}
                    </ul>
                  ) : null}
                </Space>
              }
            />
          ) : null}
        </Space>
      </Modal>
    </div>
  )
}
