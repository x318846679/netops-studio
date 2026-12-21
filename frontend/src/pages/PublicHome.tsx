import { Fragment, useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, Col, Drawer, Empty, Form, Grid, Input, Modal, Progress, Row,
  Select, Space, Statistic, Table, Tag, Typography, message,
} from 'antd'
import {
  EyeOutlined, FormOutlined, LoginOutlined, RocketOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { publicApi } from '@/api/tasks'
import { ticketsApi } from '@/api/tickets'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import {
  SLA_STATUS_META, TASK_PRIORITY_META, TASK_STATUS_META, TASK_TYPE_META,
} from '@/types/tasks'
import type {
  PublicHome as PublicHomeData, PublicModule, PublicTask, TaskStatus, TaskType,
} from '@/types/tasks'
import {
  TICKET_STATUS_META, TICKET_URGENCY_META, TICKET_URGENCY_OPTIONS, formatTicketTime, toDateTimeInput,
} from '@/types/tickets'
import type {
  GuestTicketPayload, GuestTicketReceipt, ItTicket, PublicTicket, TicketQuickWindow, TicketUrgency,
} from '@/types/tickets'

export default function PublicHome() {
  const [data, setData] = useState<PublicHomeData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reportOpen, setReportOpen] = useState(false)
  const [reportBusy, setReportBusy] = useState(false)
  const [reportReceipt, setReportReceipt] = useState<GuestTicketReceipt | null>(null)
  const [reportWindow, setReportWindow] = useState<{ start: string; end: string } | null>(null)
  const [quickOpen, setQuickOpen] = useState(false)
  const [quickData, setQuickData] = useState<TicketQuickWindow | null>(null)
  const [quickLoading, setQuickLoading] = useState(false)
  const [actionBusy, setActionBusy] = useState<number | null>(null)
  const [reportForm] = Form.useForm()

  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const screens = Grid.useBreakpoint()
  const isMobile = !!(screens.xs || (screens.sm && !screens.md))

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await publicApi.home())
    } catch (e) {
      setError(apiErrorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [])

  const loadQuick = useCallback(async () => {
    if (!user) return
    setQuickLoading(true)
    try {
      setQuickData(await ticketsApi.quickWindow())
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setQuickLoading(false)
    }
  }, [user])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (user && quickOpen) void loadQuick()
  }, [user, quickOpen, loadQuick])

  const board = data?.ticket_board ?? null
  const tickets = board?.tickets ?? []
  const ticketStats = {
    pending: tickets.filter((t) => t.status === 'pending').length,
    active: tickets.filter((t) => t.status === 'assigned' || t.status === 'in_progress').length,
    suspended: tickets.filter((t) => t.status === 'suspended').length,
  }
  const module: PublicModule | null = data?.published?.[0] ?? null
  const tasks = module?.tasks ?? []
  const doneCount = tasks.filter((t) => t.status === 'done').length
  const runningCount = tasks.filter((t) => t.status === 'in_progress').length
  const blockedCount = tasks.filter((t) => t.status === 'blocked').length
  const average = tasks.length
    ? Math.round(tasks.reduce((sum, t) => sum + t.progress, 0) / tasks.length)
    : 0

  const chooseReportWindow = (kind: 'hour' | 'today' | 'tomorrow') => {
    const now = new Date()
    let start: Date
    let hours = 2
    if (kind === 'hour') {
      start = new Date(now.getTime() + 60 * 60 * 1000)
    } else if (kind === 'today') {
      start = new Date(now)
      start.setHours(17, 0, 0, 0)
      if (start.getTime() <= now.getTime()) start = new Date(now.getTime() + 24 * 60 * 60 * 1000)
    } else {
      start = new Date(now)
      start.setDate(start.getDate() + 1)
      start.setHours(9, 0, 0, 0)
      hours = 4
    }
    const end = new Date(start.getTime() + hours * 60 * 60 * 1000)
    setReportWindow({ start: toDateTimeInput(start.toISOString()), end: toDateTimeInput(end.toISOString()) })
  }

  const submitReport = async (values: Record<string, unknown>) => {
    setReportBusy(true)
    try {
      const payload: GuestTicketPayload = {
        title: String(values.title).trim(),
        description: String(values.description).trim(),
        requester: String(values.requester).trim(),
        urgency: (values.urgency ?? 'medium') as TicketUrgency,
      }
      if (reportWindow) {
        payload.start_at = new Date(reportWindow.start).toISOString()
        payload.end_at = new Date(reportWindow.end).toISOString()
      }
      const receipt = await publicApi.createTicket(payload)
      setReportReceipt(receipt)
      message.success(receipt.message)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setReportBusy(false)
    }
  }

  const runQuickAction = async (ticket: ItTicket, action: 'assign' | 'start' | 'suspend' | 'resume' | 'complete') => {
    setActionBusy(ticket.id)
    try {
      if (action === 'assign') await ticketsApi.assign(ticket.id)
      else if (action === 'start') await ticketsApi.update(ticket.id, { status: 'in_progress' })
      else if (action === 'suspend') await ticketsApi.suspend(ticket.id)
      else if (action === 'resume') await ticketsApi.resume(ticket.id)
      else await ticketsApi.complete(ticket.id)
      message.success('操作成功')
      await Promise.all([loadQuick(), load()])
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setActionBusy(null)
    }
  }

  const renderQuickActions = (ticket: ItTicket) => {
    const busy = actionBusy === ticket.id
    return (
      <Space key={`actions-${ticket.id}`} size={4} wrap style={{ marginTop: 8 }}>
        <Button key="assign" size="small" type="primary" loading={busy}
          disabled={busy || ticket.status === 'done' || ticket.status === 'suspended'}
          onClick={() => void runQuickAction(ticket, 'assign')}>派单</Button>
        {ticket.status === 'suspended' ? (
          <Button key="resume" size="small" disabled={busy} onClick={() => void runQuickAction(ticket, 'resume')}>恢复</Button>
        ) : (
          <Button key="suspend" size="small" disabled={busy || ticket.status === 'done' || ticket.status === 'cancelled'}
            onClick={() => void runQuickAction(ticket, 'suspend')}>挂起</Button>
        )}
        <Button key="complete" size="small" disabled={busy || ticket.status === 'done' || ticket.status === 'suspended'}
          onClick={() => void runQuickAction(ticket, 'complete')}>完成</Button>
        <Button key="open" size="small" onClick={() => navigate('/tickets')}>工单台</Button>
      </Space>
    )
  }

  const renderQuickTicket = (ticket: ItTicket) => (
    <Card key={ticket.id} size="small" className="task-mobile-card" style={{ marginBottom: 8 }}>
      <div key="title" className="public-task-title">
        <Typography.Text strong>{ticket.title}</Typography.Text>
        <Tag color={TICKET_STATUS_META[ticket.status]?.color}>
          {TICKET_STATUS_META[ticket.status]?.label ?? ticket.status}
        </Tag>
      </div>
      <div key="meta" className="public-task-meta">
        <Space key="tags" size={6} wrap>
          <Tag color={TICKET_URGENCY_META[ticket.urgency]?.color}>
            {TICKET_URGENCY_META[ticket.urgency]?.label ?? ticket.urgency}
          </Tag>
          <span>{ticket.code}</span>
          <span>{formatTicketTime(ticket.start_at)} → {formatTicketTime(ticket.end_at)}</span>
          <span>{ticket.assigned_to_name ?? '待派单'}</span>
        </Space>
      </div>
      {renderQuickActions(ticket)}
    </Card>
  )

  const renderTicketBoard = () => {
    if (!board || tickets.length === 0) return null
    return (
      <section key="ticket-board" id="ticket-board" className="public-section">
        <Typography.Title key="title" level={4} style={{ marginTop: 8 }}>{board.title}</Typography.Title>
        <Row key="stats" gutter={[12, 12]} style={{ marginBottom: 12 }}>
          <Col key="pending" xs={12} md={8}><Card size="small"><Statistic title="待派单" value={ticketStats.pending} /></Card></Col>
          <Col key="active" xs={12} md={8}><Card size="small"><Statistic title="处理中" value={ticketStats.active} /></Card></Col>
          <Col key="suspended" xs={12} md={8}><Card size="small"><Statistic title="已挂起" value={ticketStats.suspended} /></Card></Col>
        </Row>
        <Card key="list" size="small">
          {isMobile ? (
            <Row key="cards" gutter={[8, 8]}>
              {tickets.map((ticket) => (
                <Col span={24} key={ticket.id}>
                  <Card size="small" className="public-ticket-card">
                    <div key="title" className="public-task-title">
                      <Typography.Text strong>{ticket.code} · {ticket.title}</Typography.Text>
                      <Tag color={TICKET_STATUS_META[ticket.status]?.color}>
                        {TICKET_STATUS_META[ticket.status]?.label ?? ticket.status}
                      </Tag>
                    </div>
                    <div key="meta" className="public-task-meta">
                      <Space key="tags" size={6} wrap>
                        <Tag color={TICKET_URGENCY_META[ticket.urgency]?.color}>
                          {TICKET_URGENCY_META[ticket.urgency]?.label ?? ticket.urgency}
                        </Tag>
                        <span>{formatTicketTime(ticket.start_at)} → {formatTicketTime(ticket.end_at)}</span>
                        <span>{ticket.assigned_to_name ?? '待派单'}</span>
                        <span>{ticket.estimated_minutes} 分钟</span>
                      </Space>
                    </div>
                  </Card>
                </Col>
              ))}
            </Row>
          ) : (
            <Table<PublicTicket>
              rowKey="id"
              size="small"
              dataSource={tickets}
              pagination={false}
              scroll={{ x: 860 }}
              locale={{ emptyText: '暂无工单' }}
              columns={[
                { title: '编号', dataIndex: 'code', width: 90 },
                { title: '工单', dataIndex: 'title', ellipsis: true },
                {
                  key: 'status', title: '状态', dataIndex: 'status', width: 90,
                  render: (value: PublicTicket['status']) => (
                    <Tag color={TICKET_STATUS_META[value]?.color}>{TICKET_STATUS_META[value]?.label ?? value}</Tag>
                  ),
                },
                {
                  key: 'urgency', title: '紧急度', dataIndex: 'urgency', width: 80,
                  render: (value: PublicTicket['urgency']) => (
                    <Tag color={TICKET_URGENCY_META[value]?.color}>{TICKET_URGENCY_META[value]?.label ?? value}</Tag>
                  ),
                },
                {
                  key: 'window', title: '计划窗口', width: 190,
                  render: (_: unknown, row: PublicTicket) => (
                    <span>{formatTicketTime(row.start_at)} → {formatTicketTime(row.end_at)}</span>
                  ),
                },
                { title: '执行人', dataIndex: 'assigned_to_name', width: 100, render: (v) => v ?? '待派单' },
                { title: '预估', dataIndex: 'estimated_minutes', width: 80, render: (v: number) => `${v} 分钟` },
              ]}
            />
          )}
        </Card>
      </section>
    )
  }

  const renderTaskModule = () => {
    if (!module) return null
    return (
      <section key="task-module" className="public-section">
        <Typography.Title key="title" level={4} style={{ marginTop: 8 }}>{module.title}</Typography.Title>
        <Row key="stats" gutter={[16, 16]} style={{ marginBottom: 16 }}>
          <Col key="total" xs={12} md={6}><Card size="small"><Statistic title="任务总数" value={tasks.length} /></Card></Col>
          <Col key="running" xs={12} md={6}><Card size="small"><Statistic title="进行中" value={runningCount} /></Card></Col>
          <Col key="blocked" xs={12} md={6}>
            <Card size="small">
              <Statistic title="已阻塞" value={blockedCount}
                valueStyle={{ color: blockedCount > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
          <Col key="done" xs={12} md={6}>
            <Card size="small">
              <Statistic title="已完成" value={doneCount}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>({tasks.length ? Math.round((doneCount / tasks.length) * 100) : 0}%)</span>} />
            </Card>
          </Col>
          <Col key="progress" xs={24} md={24}>
            <Card size="small">
              <div key="progress-hint" style={{ fontSize: 13, marginBottom: 8 }}>整体平均进度 {average}%</div>
              <Progress key="progress-bar" percent={average} />
            </Card>
          </Col>
        </Row>
        <Card key="list" size="small">
          {isMobile ? (
            <Row key="cards" gutter={[8, 8]}>
              {tasks.map((task) => (
                <Col span={24} key={task.id}>
                  <Card size="small" className="public-task-card">
                    <div key="title" className="public-task-title">
                      <Typography.Text strong>{task.title}</Typography.Text>
                      <Tag color={TASK_STATUS_META[task.status]?.color}>
                        {TASK_STATUS_META[task.status]?.label ?? task.status}
                      </Tag>
                    </div>
                    <div key="meta" className="public-task-meta">
                      <Space key="tags" size={8} wrap>
                        <Tag color={TASK_TYPE_META[task.task_type]?.color}>
                          {TASK_TYPE_META[task.task_type]?.label ?? task.task_type}
                        </Tag>
                        <Tag color={TASK_PRIORITY_META[task.priority]?.color}>
                          {TASK_PRIORITY_META[task.priority]?.label ?? task.priority}
                        </Tag>
                        {task.sla_status ? (
                          <Tag color={SLA_STATUS_META[task.sla_status]?.color}>
                            {SLA_STATUS_META[task.sla_status]?.label}
                          </Tag>
                        ) : null}
                        <span>{task.assignee ?? '未指派'}</span>
                        <span>{task.due_date ?? '无截止日'}</span>
                      </Space>
                    </div>
                    <Progress key="progress" percent={task.progress} size="small" style={{ marginBottom: 0 }} />
                  </Card>
                </Col>
              ))}
            </Row>
          ) : (
            <Table<PublicTask>
              rowKey="id"
              size="small"
              dataSource={tasks}
              pagination={false}
              scroll={{ x: 900 }}
              locale={{ emptyText: '暂无任务' }}
              columns={[
                { title: '任务', dataIndex: 'title', ellipsis: true },
                {
                  key: 'type', title: '类型', dataIndex: 'task_type', width: 100,
                  render: (value: TaskType) => (
                    <Tag color={TASK_TYPE_META[value]?.color}>{TASK_TYPE_META[value]?.label ?? value}</Tag>
                  ),
                },
                {
                  key: 'status', title: '状态', dataIndex: 'status', width: 90,
                  render: (value: TaskStatus) => (
                    <Tag color={TASK_STATUS_META[value]?.color}>{TASK_STATUS_META[value]?.label ?? value}</Tag>
                  ),
                },
                {
                  key: 'priority', title: '优先级', dataIndex: 'priority', width: 90,
                  render: (value: keyof typeof TASK_PRIORITY_META) => (
                    <Tag color={TASK_PRIORITY_META[value]?.color}>{TASK_PRIORITY_META[value]?.label ?? value}</Tag>
                  ),
                },
                {
                  key: 'sla', title: 'SLA', dataIndex: 'sla_status', width: 100,
                  render: (value: keyof typeof SLA_STATUS_META | null) => (
                    value ? <Tag color={SLA_STATUS_META[value]?.color}>{SLA_STATUS_META[value]?.label}</Tag> : '-'
                  ),
                },
                {
                  key: 'progress', title: '进度', dataIndex: 'progress', width: 150,
                  render: (value: number) => <Progress percent={value} size="small" style={{ marginBottom: 0 }} />,
                },
                { title: '负责人', dataIndex: 'assignee', width: 90, render: (v) => v ?? '-' },
                { title: '截止日期', dataIndex: 'due_date', width: 110, render: (v) => v ?? '-' },
              ]}
            />
          )}
        </Card>
      </section>
    )
  }

  return (
    <div className="public-home">
      <header key="header" className="public-header">
        <div key="brand" className="public-brand">
          <span key="mark" className="mark">NO</span>
          <span key="name" className="name">{data?.app_name ?? 'NetOps Studio'}</span>
        </div>
        <Space key="header-actions" size={12}>
          {user ? (
            <Button key="dashboard" type="primary" icon={<RocketOutlined />} onClick={() => navigate('/dashboard')}>进入系统</Button>
          ) : (
            <Button key="login" type="primary" icon={<LoginOutlined />} onClick={() => navigate('/login')}>登录</Button>
          )}
        </Space>
      </header>

      <main key="main" className="public-main">
        <section key="hero" className="public-hero">
          <Typography.Title key="title" level={2} style={{ marginBottom: 8 }}>
            {data?.app_name ?? 'NetOps Studio'}
          </Typography.Title>
          <Typography.Paragraph key="intro" type="secondary" style={{ fontSize: 15, maxWidth: 720 }}>
            工单状态一屏可见；一线同事无需登录即可报障；工程师登录后使用快捷窗口直接处理。
          </Typography.Paragraph>
          <Space key="quick-actions" wrap size={8} className="public-actions">
            <Button key="report" icon={<FormOutlined />} type="primary" onClick={() => setReportOpen(true)}>游客报单</Button>
            <Button key="board" icon={<EyeOutlined />}
              onClick={() => document.getElementById('ticket-board')?.scrollIntoView({ behavior: 'smooth', block: 'start' })}>
              工单状态
            </Button>
            {user ? (
              <Button key="engineer" icon={<ThunderboltOutlined />} onClick={() => setQuickOpen(true)}>工程师快捷窗口</Button>
            ) : (
              <Button key="engineer-login" icon={<ThunderboltOutlined />} onClick={() => navigate('/login')}>工程师入口</Button>
            )}
          </Space>
        </section>

        {error ? (
          <Alert key="error" type="error" showIcon message="公开内容加载失败" description={error} style={{ marginBottom: 16 }} />
        ) : null}

        {loading ? (
          <Card key="loading" loading />
        ) : (
          <Fragment key="loaded">
            {renderTicketBoard()}
            {renderTaskModule()}
            {!board && !module ? (
              <Card key="empty">
                <Empty description="暂未公开发布任何模块" image={Empty.PRESENTED_IMAGE_SIMPLE} />
              </Card>
            ) : null}
          </Fragment>
        )}
      </main>

      <footer key="footer" className="public-footer">
        <span>{data?.app_name ?? 'NetOps Studio'} · 公开页面仅展示工单与任务摘要，报障由值班工程师处理</span>
      </footer>

      <Modal
        key="report-modal"
        title="游客报单"
        open={reportOpen}
        onCancel={() => setReportOpen(false)}
        footer={null}
        width={isMobile ? 'calc(100vw - 16px)' : 520}
        className={isMobile ? 'task-mobile-form' : undefined}
      >
        {reportReceipt ? (
          <Alert key="receipt" type="success" showIcon style={{ marginBottom: 12 }}
            message={`报单成功 ${reportReceipt.code}`}
            description={`${reportReceipt.message} 计划窗口：${formatTicketTime(reportReceipt.start_at)} → ${formatTicketTime(reportReceipt.end_at)}`} />
        ) : null}
        <Form key="report-form" form={reportForm} layout="vertical" initialValues={{ urgency: 'medium' }} onFinish={(values) => void submitReport(values)}>
          <Form.Item key="requester" name="requester" label="联系人 / 来源" rules={[
            { required: true, whitespace: true, message: '请填写联系人或来源' },
            { max: 64, message: '联系人最多 64 个字' },
          ]}>
            <Input placeholder="例如：财务部 张同事 / 监控告警" />
          </Form.Item>
          <Form.Item key="title" name="title" label="问题标题" rules={[
            { required: true, whitespace: true, message: '请简要描述问题' },
            { min: 4, max: 200, message: '问题标题至少 4 个字，最多 200 个字' },
          ]}>
            <Input placeholder="例如：三楼会议室投影无法连接" />
          </Form.Item>
          <Form.Item key="description" name="description" label="现象与影响" rules={[
            { required: true, whitespace: true, message: '请补充现象与影响范围' },
            { min: 5, max: 2000, message: '请至少用 5 个字说明现象与影响' },
          ]}>
            <Input.TextArea rows={3} placeholder="现象、影响范围、现场位置、已尝试操作" />
          </Form.Item>
          <Form.Item key="urgency" name="urgency" label="紧急程度">
            <Select options={TICKET_URGENCY_OPTIONS} />
          </Form.Item>
          <Form.Item key="window" label="期望处理时间（可选）">
            <Space key="window-buttons" wrap size={6}>
              <Button key="hour" size="small" onClick={() => chooseReportWindow('hour')}>1 小时后</Button>
              <Button key="today" size="small" onClick={() => chooseReportWindow('today')}>今天下班前</Button>
              <Button key="tomorrow" size="small" onClick={() => chooseReportWindow('tomorrow')}>明天上午</Button>
            </Space>
            <div key="window-hint" style={{ fontSize: 12, color: '#888', marginTop: 6 }}>
              {reportWindow
                ? `已选：${formatTicketTime(reportWindow.start)} → ${formatTicketTime(reportWindow.end)}`
                : '不选择则由值班工程师按空闲窗口安排'}
            </div>
          </Form.Item>
          <Form.Item key="submit">
            <Space key="submit-actions" wrap>
              <Button key="submit" type="primary" htmlType="submit" loading={reportBusy}>提交工单</Button>
              <Button key="again" disabled={!reportReceipt} onClick={() => {
                reportForm.resetFields()
                reportForm.setFieldsValue({ urgency: 'medium' })
                setReportWindow(null)
                setReportReceipt(null)
              }}>再报一单</Button>
            </Space>
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        key="quick-drawer"
        title="工程师快捷窗口"
        open={quickOpen && !!user}
        onClose={() => setQuickOpen(false)}
        width={isMobile ? '100%' : 560}
        className="task-mobile-drawer"
        extra={<Button key="full" size="small" onClick={() => navigate('/tickets')}>完整工单台</Button>}
      >
        {quickLoading ? (
          <Card key="loading" loading />
        ) : quickData ? (
          <Space key="quick-content" direction="vertical" size={12} style={{ width: '100%' }}>
            <Row key="cards" gutter={[8, 8]}>
              <Col key="mine" xs={8}><Card size="small"><Statistic title="我的在办" value={quickData.stats.my_active} /></Card></Col>
              <Col key="triage" xs={8}><Card size="small"><Statistic title="待分流" value={quickData.stats.triage} /></Card></Col>
              <Col key="suspended" xs={8}><Card size="small"><Statistic title="我挂起" value={quickData.stats.my_suspended} /></Card></Col>
            </Row>
            <div key="mine-section">
              <Typography.Title key="mine-title" level={5}>我的工单（近 3 天）</Typography.Title>
              {quickData.my_tickets.length
                ? quickData.my_tickets.map((ticket) => renderQuickTicket(ticket))
                : <Empty key="mine-empty" description="近期没有分配给我的工单" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
            </div>
            <div key="triage-section">
              <Typography.Title key="triage-title" level={5}>待分流高优</Typography.Title>
              {quickData.triage_tickets.length
                ? quickData.triage_tickets.map((ticket) => renderQuickTicket(ticket))
                : <Empty key="triage-empty" description="暂无待分流高优工单" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
            </div>
          </Space>
        ) : (
          <Empty key="quick-empty" description="登录后可查看快捷窗口" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Drawer>
    </div>
  )
}
