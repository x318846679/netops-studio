import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Col, Drawer, Empty, Grid, Input, Modal, Progress, Row, Segmented, Select, Space,
  Statistic, Switch, Table, Tag, Tooltip, Typography, message,
} from 'antd'
import {
  AlertOutlined, AppstoreOutlined, BarsOutlined, CheckOutlined, FilterOutlined, PlusOutlined,
  RightOutlined, UnorderedListOutlined,
} from '@ant-design/icons'
import AiAssistant from '@/components/AiAssistant'
import { IT_TASK_MODULE_KEY, tasksApi } from '@/api/tasks'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import {
  SCHEDULE_HEALTH_META, SCHEDULE_HEALTH_OPTIONS, SLA_STATUS_OPTIONS, TASK_PRIORITY_META,
  TASK_PRIORITY_OPTIONS, TASK_STATUS_META, TASK_STATUS_OPTIONS, TASK_TYPE_META,
  TASK_TYPE_OPTIONS, formatMinutes,
} from '@/types/tasks'
import type {
  PriorityMatrix, Publication, ScheduleConflict, SlaPolicy, SlaStatus, TaskDetail, TaskStatus,
  TaskStatistics, TaskWorkload, Workflow, WorkTask, WorkingCalendar,
} from '@/types/tasks'
import TaskFormModal from './TaskFormModal'
import TaskDetailDrawer from './TaskDetailDrawer'
import TaskTimeline from './TaskTimeline'
import SlaBadge from './SlaBadge'

const STATUS_COLUMNS: TaskStatus[] = ['pending', 'in_progress', 'blocked', 'done']

type ViewMode = 'board' | 'list' | 'timeline'

/** 保存视图：常用筛选组合一键切换 */
const SAVED_VIEWS = [
  { key: 'all', label: '全部任务' },
  { key: 'mine', label: '我的任务' },
  { key: 'warning', label: '临近超时' },
  { key: 'breached', label: '已超期' },
  { key: 'blocked', label: '阻塞中' },
  { key: 'week', label: '本周到期' },
  { key: 'risk', label: '排期有风险' },
] as const

type SavedViewKey = typeof SAVED_VIEWS[number]['key']

export default function Tasks() {
  const [tasks, setTasks] = useState<WorkTask[]>([])
  const [stats, setStats] = useState<TaskStatistics | null>(null)
  const [publication, setPublication] = useState<Publication | null>(null)
  const [workflow, setWorkflow] = useState<Workflow | null>(null)
  const [matrix, setMatrix] = useState<PriorityMatrix | null>(null)
  const [policies, setPolicies] = useState<SlaPolicy[]>([])
  const [workload, setWorkload] = useState<TaskWorkload[]>([])
  const [criticalIds, setCriticalIds] = useState<number[]>([])
  const [calendars, setCalendars] = useState<WorkingCalendar[]>([])
  const [conflicts, setConflicts] = useState<ScheduleConflict[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [view, setView] = useState<ViewMode>('board')
  const [savedView, setSavedView] = useState<SavedViewKey>('all')
  const [keyword, setKeyword] = useState('')
  const [statusFilter, setStatusFilter] = useState<TaskStatus | undefined>()
  const [priorityFilter, setPriorityFilter] = useState<string | undefined>()
  const [assigneeFilter, setAssigneeFilter] = useState('')
  const [categoryFilter, setCategoryFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState<string | undefined>()
  const [slaFilter, setSlaFilter] = useState<string | undefined>()
  const [healthFilter, setHealthFilter] = useState<string | undefined>()

  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<WorkTask | null>(null)
  const [detail, setDetail] = useState<TaskDetail | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [filterOpen, setFilterOpen] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)

  const screens = Grid.useBreakpoint()
  const isMobile = !!(screens.xs || (screens.sm && !screens.md))
  const user = useAuthStore((s) => s.user)
  const myName = user?.display_name || user?.username || ''

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const effectiveStatus = savedView === 'blocked' ? 'blocked' : statusFilter
      const effectiveSla = savedView === 'warning'
        ? 'warning'
        : savedView === 'breached'
          ? 'breached'
          : slaFilter
      const effectiveAssignee = savedView === 'mine' ? myName : assigneeFilter.trim() || undefined
      const effectiveHealth = savedView === 'risk' ? 'risk' : healthFilter
      let dueBefore: string | undefined
      if (savedView === 'week') {
        const target = new Date()
        target.setDate(target.getDate() + 7)
        dueBefore = target.toISOString().slice(0, 10)
      }
      const [rows, stat, pubs, wf, mx, sla, load_, crit, cals, confs] = await Promise.all([
        tasksApi.list({
          keyword: keyword.trim() || undefined,
          status: effectiveStatus,
          priority: priorityFilter as never,
          assignee: effectiveAssignee,
          category: categoryFilter.trim() || undefined,
          task_type: typeFilter as never,
          sla_status: effectiveSla as never,
          due_before: dueBefore,
          health: effectiveHealth as never,
        }),
        tasksApi.statistics(),
        tasksApi.publications(),
        tasksApi.workflow(),
        tasksApi.priorityMatrix(),
        tasksApi.slaPolicies(),
        tasksApi.workload(),
        tasksApi.criticalPath(),
        tasksApi.calendars(),
        tasksApi.scheduleConflicts(),
      ])
      setTasks(rows)
      setStats(stat)
      const pub = pubs[0] ?? null
      setPublication(pub && pub.title === 'IT 工作任务进度'
        ? { ...pub, title: 'IT 项目管理进度' }
        : pub)
      setWorkflow(wf)
      setMatrix(mx)
      setPolicies(sla)
      setWorkload(load_)
      setCriticalIds(crit)
      setCalendars(cals)
      setConflicts(confs)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }, [keyword, statusFilter, priorityFilter, assigneeFilter, categoryFilter, typeFilter, slaFilter, healthFilter, savedView, myName])

  useEffect(() => { void load() }, [load])

  const openDetail = async (id: number) => {
    try {
      setDetail(await tasksApi.get(id))
      setDetailOpen(true)
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  const submitForm = async (values: Record<string, unknown>) => {
    setSaving(true)
    try {
      const dependsOn = Array.isArray(values.depends_on) ? (values.depends_on as number[]) : []
      const payload = { ...values }
      delete payload.depends_on
      let taskId = editing?.id
      if (editing) {
        await tasksApi.update(editing.id, payload)
        message.success('任务已更新')
      } else {
        const created = await tasksApi.create(payload)
        taskId = created.id
        message.success('任务已创建')
      }
      if (taskId && dependsOn.length) {
        for (const dep of dependsOn) {
          try {
            await tasksApi.addDependency(taskId, dep)
          } catch (error) {
            message.warning(`依赖设置失败：${apiErrorMessage(error)}`)
          }
        }
      }
      setFormOpen(false)
      setEditing(null)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const removeTask = (task: WorkTask) => {
    Modal.confirm({
      title: `确认删除任务「${task.title}」？`,
      content: '任务的进度记录会一并删除，该操作不可恢复。',
      okText: '确认删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await tasksApi.remove(task.id)
          message.success('任务已删除')
          setDetailOpen(false)
          await load()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const pushProgress = async (id: number, payload: Record<string, unknown>) => {
    setSaving(true)
    try {
      await tasksApi.updateProgress(id, payload)
      message.success('进度已记录')
      setDetail(await tasksApi.get(id))
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const quickProgress = async (task: WorkTask, delta: number) => {
    if (task.progress >= 100) return
    setSaving(true)
    try {
      await tasksApi.updateProgress(task.id, { progress: Math.min(100, task.progress + delta) })
      message.success('进度已更新')
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const quickComplete = (task: WorkTask) => {
    const allowed = workflow?.transitions[task.status]?.includes('done')
      ?? (task.status === 'in_progress')
    if (!allowed) {
      message.info('当前状态不能直接完成，请打开详情按流程流转')
      return
    }
    setSaving(true)
    void tasksApi.updateProgress(task.id, { progress: 100, status: 'done' })
      .then(() => { message.success('任务已完成'); return load() })
      .catch((error) => message.error(apiErrorMessage(error)))
      .finally(() => setSaving(false))
  }

  const resetFilters = () => {
    setSavedView('all')
    setStatusFilter(undefined)
    setPriorityFilter(undefined)
    setTypeFilter(undefined)
    setSlaFilter(undefined)
    setHealthFilter(undefined)
    setAssigneeFilter('')
    setCategoryFilter('')
    setKeyword('')
  }

  const addDependency = async (id: number, dependsOnId: number) => {
    try {
      await tasksApi.addDependency(id, dependsOnId)
      message.success('依赖已添加')
      setDetail(await tasksApi.get(id))
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  const removeDependency = async (dependencyId: number) => {
    try {
      await tasksApi.removeDependency(dependencyId)
      message.success('依赖已删除')
      if (detail) setDetail(await tasksApi.get(detail.id))
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  const togglePublish = async (checked: boolean) => {
    try {
      const result = await tasksApi.setPublication(IT_TASK_MODULE_KEY, {
        published: checked,
        title: publication?.title && publication.title !== 'IT 工作任务进度'
          ? publication.title
          : 'IT 项目管理进度',
      })
      setPublication(result)
      message.success(checked ? '模块已公开到首页，未登录用户即可查看' : '模块已取消公开')
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  const grouped = useMemo(() => {
    const map: Record<string, WorkTask[]> = { pending: [], in_progress: [], blocked: [], done: [] }
    tasks.forEach((task) => {
      ;(map[task.status] ?? map.pending).push(task)
    })
    return map
  }, [tasks])

  const overdueCount = useMemo(() => {
    const now = Date.now()
    return tasks.filter((t) => t.due_date && new Date(t.due_date).getTime() < now && t.status !== 'done').length
  }, [tasks])

  const policyByPriority = useMemo(() => {
    const map: Record<string, SlaPolicy> = {}
    policies.forEach((policy) => { map[policy.priority] = policy })
    return map
  }, [policies])

  const slaHint = useCallback((task: WorkTask): string | undefined => {
    const policy = policyByPriority[task.priority]
    if (!policy) return undefined
    return `目标：响应 ${formatMinutes(policy.response_minutes)} / 解决 ${formatMinutes(policy.resolution_minutes)}`
  }, [policyByPriority])

  const viewMeta = SAVED_VIEWS.find((item) => item.key === savedView)

  const mobileGroups = STATUS_COLUMNS.map((status) => ({
    status,
    meta: TASK_STATUS_META[status],
    items: grouped[status] ?? [],
  }))

  const renderMobileTaskCard = (task: WorkTask) => {
    const overdue = task.due_date
      && new Date(task.due_date).getTime() < Date.now()
      && task.status !== 'done'
    const borderColor = task.priority === 'urgent' ? '#cf1322'
      : task.priority === 'high' ? '#fa8c16'
        : task.priority === 'medium' ? '#1668dc' : '#bfbfbf'
    return (
      <Card
        key={task.id}
        size="small"
        hoverable
        className="task-mobile-card"
        onClick={() => void openDetail(task.id)}
        style={{ borderLeft: `4px solid ${borderColor}`, marginBottom: 10 }}
      >
        <div key="title" style={{ fontWeight: 600, fontSize: 15, lineHeight: 1.5, marginBottom: 6 }}>
          {task.title}
        </div>
        <Space key="tags" size={4} wrap style={{ marginBottom: 8 }}>
          <Tag color={TASK_STATUS_META[task.status].color}>{TASK_STATUS_META[task.status].label}</Tag>
          <Tag color={TASK_PRIORITY_META[task.priority].color}>{TASK_PRIORITY_META[task.priority].label}</Tag>
          <Tag color={TASK_TYPE_META[task.task_type]?.color}>{TASK_TYPE_META[task.task_type]?.label ?? task.task_type}</Tag>
          <SlaBadge status={task.sla_status} hint={slaHint(task)} />
          {task.is_milestone ? <Tag color="purple">里程碑</Tag> : null}
          {task.health === 'late' ? <Tag color="error">延期 {task.delay_days} 天</Tag> : null}
        </Space>
        <Progress key="progress" percent={task.progress} size="small" style={{ marginBottom: 6 }} />
        <div key="meta" style={{ fontSize: 12, color: overdue ? '#cf1322' : '#888', marginBottom: 10 }}>
          截止 {task.due_date ?? '未设置'}
          {task.assignee ? ` · ${task.assignee}` : ' · 未分配'}
        </div>
        <Space key="actions" style={{ width: '100%' }}>
          <Button
            size="small"
            disabled={saving || task.progress >= 100}
            onClick={(event) => { event.stopPropagation(); void quickProgress(task, 10) }}
          >
            +10% 进度
          </Button>
          <Button
            size="small"
            type="primary"
            ghost
            disabled={saving || task.status === 'done'}
            icon={<CheckOutlined />}
            onClick={(event) => { event.stopPropagation(); quickComplete(task) }}
          >
            完成
          </Button>
          <Button
            type="link"
            size="small"
            style={{ marginLeft: 'auto' }}
            onClick={(event) => { event.stopPropagation(); void openDetail(task.id) }}
          >
            详情 <RightOutlined />
          </Button>
        </Space>
      </Card>
    )
  }

  /** 依赖映射：task_id → 前置任务 id 列表，供甘特图绘制依赖箭头 */
  const dependencyMap = useMemo(() => {
    const map: Record<number, number[]> = {}
    tasks.forEach((task) => {
      if (task.parent_id) {
        map[task.id] = [...(map[task.id] ?? []), task.parent_id]
      }
    })
    return map
  }, [tasks])

  return (
    <div>
      <Card
        title="IT 项目管理 · 进度看板"
        extra={isMobile ? (
          <Space size={6}>
            <AiAssistant module="tasks" buttonText="AI 助手" />
            <Switch
              size="small"
              checked={publication?.published ?? false}
              onChange={togglePublish}
              checkedChildren="公开"
              unCheckedChildren="未公开"
            />
          </Space>
        ) : (
          <Space wrap>
            <AiAssistant module="tasks" buttonText="AI 助手" />
            <Space size={6}>
              <span style={{ fontSize: 13 }}>公开到首页</span>
              <Switch
                checked={publication?.published ?? false}
                onChange={togglePublish}
                checkedChildren="已公开"
                unCheckedChildren="未公开"
              />
            </Space>
            <Segmented
              value={view}
              onChange={(value) => setView(value as ViewMode)}
              options={[
                { value: 'board', label: '看板', icon: <AppstoreOutlined /> },
                { value: 'list', label: '列表', icon: <UnorderedListOutlined /> },
                { value: 'timeline', label: '时间线', icon: <BarsOutlined /> },
              ]}
            />
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { setEditing(null); setFormOpen(true) }}>
              新建任务
            </Button>
          </Space>
        )}
      >
        <Alert
          type={publication?.published ? 'success' : 'info'}
          showIcon
          style={{ marginBottom: 16 }}
          message={publication?.published
            ? '本模块已公开：未登录访客可在公开首页查看任务标题、状态、进度、优先级、截止日期、负责人、任务类型与 SLA 达标状态，任务描述等内部信息不会对外展示。'
            : '本模块当前未公开：开启「公开到首页」后，未登录访客可在首页查看任务进度（仅公开摘要字段）。'}
        />

        {isMobile && (
          <Row gutter={[8, 8]} style={{ marginBottom: 12 }}>
            <Col key="m-total" span={12}><Card size="small"><Statistic title="任务总数" value={stats?.total ?? 0} /></Card></Col>
            <Col key="m-running" span={12}><Card size="small"><Statistic title="进行中" value={stats?.in_progress ?? 0} /></Card></Col>
            <Col key="m-blocked" span={12}><Card size="small"><Statistic title="已阻塞" value={stats?.blocked ?? 0} valueStyle={{ color: (stats?.blocked ?? 0) > 0 ? '#cf1322' : undefined }} /></Card></Col>
            <Col key="m-breach" span={12}><Card size="small"><Statistic title="SLA 超期" value={stats?.sla_breached ?? 0} valueStyle={{ color: (stats?.sla_breached ?? 0) > 0 ? '#cf1322' : undefined }} /></Card></Col>
          </Row>
        )}

        <Row gutter={[16, 16]} style={{ marginBottom: 16, display: isMobile ? 'none' : undefined }}>
          <Col key="total" xs={12} md={8} lg={4}>
            <Card size="small"><Statistic title="任务总数" value={stats?.total ?? 0} /></Card>
          </Col>
          <Col key="running" xs={12} md={8} lg={4}>
            <Card size="small"><Statistic title="进行中" value={stats?.in_progress ?? 0} /></Card>
          </Col>
          <Col key="blocked" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="已阻塞" value={stats?.blocked ?? 0}
                prefix={<AlertOutlined />} valueStyle={{ color: (stats?.blocked ?? 0) > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
          <Col key="done" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="已完成" value={stats?.done ?? 0}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>({stats?.completion_rate ?? 0}%)</span>} />
            </Card>
          </Col>
          <Col key="breach" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="SLA 超期" value={stats?.sla_breached ?? 0}
                valueStyle={{ color: (stats?.sla_breached ?? 0) > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
          <Col key="warning" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="临近超时" value={stats?.sla_warning ?? 0}
                valueStyle={{ color: (stats?.sla_warning ?? 0) > 0 ? '#fa8c16' : undefined }} />
            </Card>
          </Col>
          <Col key="met-rate" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="SLA 达成率" value={stats?.sla_met_rate ?? 0} suffix="%" />
            </Card>
          </Col>
          <Col key="mttr" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="中位解决时长"
                value={stats?.mttr_hours ?? 0}
                suffix="小时"
                precision={stats?.mttr_hours ? 2 : 0} />
            </Card>
          </Col>
          <Col key="overdue" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="已逾期" value={overdueCount}
                valueStyle={{ color: overdueCount > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
          <Col key="average" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="平均进度" value={stats?.average_progress ?? 0} suffix="%" />
            </Card>
          </Col>
          <Col key="unassigned" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="未分配" value={stats?.unassigned ?? 0}
                valueStyle={{ color: (stats?.unassigned ?? 0) > 0 ? '#fa8c16' : undefined }} />
            </Card>
          </Col>
          <Col key="risk" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="排期有风险" value={stats?.at_risk ?? 0}
                valueStyle={{ color: (stats?.at_risk ?? 0) > 0 ? '#fa8c16' : undefined }} />
            </Card>
          </Col>
          <Col key="delayed" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="预计延期" value={stats?.delayed ?? 0}
                valueStyle={{ color: (stats?.delayed ?? 0) > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
          <Col key="milestone" xs={12} md={8} lg={4}>
            <Card size="small"><Statistic title="里程碑" value={stats?.milestones ?? 0} /></Card>
          </Col>
          <Col key="baseline" xs={12} md={8} lg={4}>
            <Card size="small">
              <Statistic title="基线偏差" value={stats?.baseline_variance ?? 0}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>(任务)</span>}
                valueStyle={{ color: (stats?.baseline_variance ?? 0) > 0 ? '#fa8c16' : undefined }} />
            </Card>
          </Col>
        </Row>

        {isMobile ? (
          <>
            <div className="task-mobile-scroll" style={{ marginBottom: 10 }}>
              <Space size={8}>
                {SAVED_VIEWS.map((item) => (
                  <Button
                    key={item.key}
                    size="small"
                    type={savedView === item.key ? 'primary' : 'default'}
                    onClick={() => setSavedView(item.key)}
                  >
                    {item.label}
                  </Button>
                ))}
              </Space>
            </div>
            <Space style={{ width: '100%', marginBottom: 12 }}>
              <Input.Search
                placeholder="搜索标题 / 描述 / 负责人"
                allowClear
                style={{ width: 'calc(100% - 92px)' }}
                onSearch={setKeyword}
                onChange={(event) => { if (!event.target.value) setKeyword('') }}
              />
              <Button icon={<FilterOutlined />} onClick={() => setFilterOpen(true)}>筛选</Button>
            </Space>
            <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 10 }}>
              当前视图：{viewMeta?.label} · 共 {tasks.length} 条
            </Typography.Text>
          </>
        ) : (
          <>
            <Space wrap style={{ marginBottom: 12 }}>
              <Segmented
                value={savedView}
                onChange={(value) => setSavedView(value as SavedViewKey)}
                options={SAVED_VIEWS.map((item) => ({ value: item.key, label: item.label }))}
              />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                当前视图：{viewMeta?.label}
              </Typography.Text>
            </Space>

            <Space wrap style={{ marginBottom: 16 }}>
              <Input.Search
                placeholder="搜索标题 / 描述 / 负责人"
                allowClear
                style={{ width: 240 }}
                onSearch={setKeyword}
                onChange={(event) => { if (!event.target.value) setKeyword('') }}
              />
              <Select
                placeholder="状态" allowClear style={{ width: 130 }}
                options={TASK_STATUS_OPTIONS} value={statusFilter}
                onChange={(value) => setStatusFilter(value as TaskStatus | undefined)}
                disabled={savedView === 'blocked'}
              />
              <Select
                placeholder="优先级" allowClear style={{ width: 140 }}
                options={TASK_PRIORITY_OPTIONS} value={priorityFilter}
                onChange={(value) => setPriorityFilter(value as never)}
              />
              <Select
                placeholder="任务类型" allowClear style={{ width: 140 }}
                options={TASK_TYPE_OPTIONS} value={typeFilter}
                onChange={(value) => setTypeFilter(value as never)}
              />
              <Select
                placeholder="SLA 状态" allowClear style={{ width: 140 }}
                options={SLA_STATUS_OPTIONS} value={slaFilter}
                onChange={(value) => setSlaFilter(value as never)}
                disabled={savedView === 'warning' || savedView === 'breached'}
              />
              <Select
                placeholder="排期健康度" allowClear style={{ width: 140 }}
                options={SCHEDULE_HEALTH_OPTIONS} value={healthFilter}
                onChange={(value) => setHealthFilter(value as never)}
                disabled={savedView === 'risk'}
              />
              <Input
                placeholder="负责人" allowClear style={{ width: 130 }}
                value={assigneeFilter} onChange={(event) => setAssigneeFilter(event.target.value)}
                disabled={savedView === 'mine'}
              />
              <Input
                placeholder="任务分类" allowClear style={{ width: 130 }}
                value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}
              />
              <Button icon={<BarsOutlined />} onClick={() => void load()}>刷新</Button>
            </Space>
          </>
        )}

        {isMobile ? (
          <div>
            {mobileGroups.map((group) => (
              <Card
                key={group.status}
                size="small"
                title={
                  <Space>
                    <Tag color={group.meta.color}>{group.meta.label}</Tag>
                    <span style={{ fontSize: 12, color: '#888' }}>{group.items.length} 条</span>
                  </Space>
                }
                style={{ marginBottom: 12 }}
              >
                {group.items.length === 0 ? (
                  <Empty description="暂无任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
                ) : group.items.map(renderMobileTaskCard)}
              </Card>
            ))}
          </div>
        ) : view === 'board' ? (
          <Row gutter={12}>
            {STATUS_COLUMNS.map((status) => {
              const meta = TASK_STATUS_META[status]
              const items = grouped[status] ?? []
              return (
                <Col xs={24} md={12} xl={6} key={status}>
                  <Card
                    size="small"
                    title={<Space><Tag color={meta.color}>{meta.label}</Tag><span style={{ fontSize: 12, color: '#888' }}>{items.length}</span></Space>}
                    styles={{ body: { minHeight: 160, maxHeight: 520, overflowY: 'auto' } }}
                  >
                    {items.length === 0 ? (
                      <Empty description="暂无任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
                    ) : (
                      <Space direction="vertical" size={8} style={{ width: '100%' }}>
                        {items.map((task) => (
                          <Card
                            key={task.id}
                            size="small"
                            hoverable
                            onClick={() => void openDetail(task.id)}
                            style={{ borderLeft: `3px solid ${
                              task.priority === 'urgent' ? '#cf1322'
                                : task.priority === 'high' ? '#fa8c16'
                                  : task.priority === 'medium' ? '#1668dc' : '#bfbfbf'
                            }` }}
                          >
                            <div key="title" style={{ fontWeight: 500, marginBottom: 4 }}>{task.title}</div>
                            <Space key="tags" size={4} wrap style={{ marginBottom: 6 }}>
                              <Tag color={TASK_TYPE_META[task.task_type]?.color}>
                                {TASK_TYPE_META[task.task_type]?.label}
                              </Tag>
                              <Tag color={TASK_PRIORITY_META[task.priority].color}>
                                {TASK_PRIORITY_META[task.priority].label}
                              </Tag>
                              {task.category ? <Tag>{task.category}</Tag> : null}
                              {task.assignee ? <Tag color="blue">{task.assignee}</Tag> : null}
                              <SlaBadge status={task.sla_status} hint={slaHint(task)} />
                              {task.is_milestone ? <Tag color="purple">里程碑</Tag> : null}
                              {task.health === 'late'
                                ? <Tag color="error">预计延期 {task.delay_days} 天</Tag>
                                : task.health === 'at_risk'
                                  ? <Tag color="warning">排期有风险</Tag>
                                  : null}
                              {criticalIds.includes(task.id) ? <Tag color="gold">关键路径</Tag> : null}
                            </Space>
                            <Progress key="progress" percent={task.progress} size="small" style={{ marginBottom: 4 }} />
                            <div key="meta" style={{ fontSize: 11, color: '#888' }}>
                              截止：{task.due_date ?? '未设置'}
                              {task.estimate_hours ? ` · 估算 ${task.estimate_hours}h` : ''}
                            </div>
                          </Card>
                        ))}
                      </Space>
                    )}
                  </Card>
                </Col>
              )
            })}
          </Row>
        ) : view === 'list' ? (
          <Table<WorkTask>
            rowKey="id"
            size="small"
            loading={loading}
            dataSource={tasks}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            onRow={(record) => ({ onClick: () => void openDetail(record.id), style: { cursor: 'pointer' } })}
            // 固定列宽总和大于容器时，弹性标题列会被压成 0 宽度而不可见，故显式设置横向滚动
            scroll={{ x: 'max-content' }}
            columns={[
              { title: '标题', dataIndex: 'title', width: 240, ellipsis: true },
              {
                title: '类型', dataIndex: 'task_type', width: 100,
                render: (value: keyof typeof TASK_TYPE_META) => (
                  <Tag color={TASK_TYPE_META[value]?.color}>{TASK_TYPE_META[value]?.label ?? value}</Tag>
                ),
              },
              {
                title: '状态', dataIndex: 'status', width: 90,
                render: (value: TaskStatus) => (
                  <Tag color={TASK_STATUS_META[value].color}>{TASK_STATUS_META[value].label}</Tag>
                ),
              },
              {
                title: '优先级', dataIndex: 'priority', width: 90,
                render: (value: keyof typeof TASK_PRIORITY_META) => (
                  <Tag color={TASK_PRIORITY_META[value]?.color}>{TASK_PRIORITY_META[value]?.label ?? value}</Tag>
                ),
              },
              {
                title: 'SLA', dataIndex: 'sla_status', width: 110,
                render: (v: SlaStatus | null, record: WorkTask) => (
                  <SlaBadge status={v} hint={slaHint(record)} />
                ),
              },
              {
                title: '排期', dataIndex: 'health', width: 150,
                render: (v: string | null, record: WorkTask) => {
                  if (!v) return '-'
                  const meta = SCHEDULE_HEALTH_META[v as keyof typeof SCHEDULE_HEALTH_META]
                  return (
                    <Space size={4}>
                      <Tag color={meta?.color}>{meta?.label ?? v}</Tag>
                      {record.delay_days != null && record.delay_days > 0 ? (
                        <Tag color="error">延期{record.delay_days}天</Tag>
                      ) : null}
                    </Space>
                  )
                },
              },
              {
                title: '工期', dataIndex: 'duration_days', width: 90,
                render: (value: number | null, record: WorkTask) => (
                  record.is_milestone ? <Tag color="purple">里程碑</Tag> : `${value ?? '—'} d`
                ),
              },
              {
                title: '进度', dataIndex: 'progress', width: 150,
                render: (value: number) => <Progress percent={value} size="small" style={{ marginBottom: 0 }} />,
              },
              { title: '负责人', dataIndex: 'assignee', width: 90, render: (v) => v ?? '-' },
              {
                title: '工时', dataIndex: 'estimate_hours', width: 110,
                render: (value: number | null, record: WorkTask) => (
                  <span style={{ fontSize: 12 }}>
                    {value ?? '-'} / {record.spent_hours ?? '-'} h
                  </span>
                ),
              },
              { title: '截止日期', dataIndex: 'due_date', width: 110, render: (v) => v ?? '-' },
            ]}
          />
        ) : (
          <Card size="small">
            <TaskTimeline
              tasks={tasks}
              onOpen={(id) => void openDetail(id)}
              criticalIds={criticalIds}
              dependencies={dependencyMap}
            />
          </Card>
        )}

        {isMobile && (
          <Button block style={{ marginTop: 12, marginBottom: 4 }} onClick={() => setShowAdvanced((value) => !value)}>
            {showAdvanced ? '收起排期 / 日历 / 负载等管理信息' : '查看排期 / 日历 / 负载等管理信息'}
          </Button>
        )}
        {!isMobile || showAdvanced ? (
          <>
            {conflicts.length > 0 ? (
              <Card size="small" title="排期依赖冲突" style={{ marginTop: 16 }}>
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="以下任务的前置依赖与计划时间存在冲突"
              description="系统采用「保留缓冲 + 冲突提示」策略：前置延期不会自动改写下游计划日期，请人工确认后调整计划或缓冲时间。"
            />
            <Table<ScheduleConflict>
              rowKey="task_id"
              size="small"
              pagination={false}
              dataSource={conflicts}
              columns={[
                {
                  title: '任务', dataIndex: 'title', width: 240, ellipsis: true,
                  render: (value: string, record) => (
                    <a onClick={() => void openDetail(record.task_id)}>{value}</a>
                  ),
                },
                { title: '计划开始', dataIndex: 'start_date', width: 110, render: (v) => v ?? '-' },
                { title: '计划截止', dataIndex: 'due_date', width: 110, render: (v) => v ?? '-' },
                {
                  title: '冲突说明', dataIndex: 'conflicts',
                  render: (value: string[]) => (
                    <ul style={{ margin: 0, paddingLeft: 16 }}>
                      {value.map((item) => <li key={item} style={{ fontSize: 12 }}>{item}</li>)}
                    </ul>
                  ),
                },
              ]}
            />
          </Card>
        ) : null}

        {calendars.length > 0 ? (
          <Card size="small" title="工作日历（有效工作时间口径）" style={{ marginTop: 16 }}>
            <Table<WorkingCalendar>
              rowKey="key"
              size="small"
              pagination={false}
              dataSource={calendars}
              columns={[
                { title: '日历', dataIndex: 'label', width: 160 },
                {
                  title: '工作日', dataIndex: 'weekdays', width: 130,
                  render: (value: number[]) => (
                    value.length === 7
                      ? '每天'
                      : value.map((d) => ['一', '二', '三', '四', '五', '六', '日'][d] ?? d).join(' ')
                  ),
                },
                {
                  title: '工作时段', dataIndex: 'time_windows', width: 190,
                  render: (value: { start: string; end: string }[]) => (
                    <span style={{ fontSize: 12 }}>
                      {value.map((item) => `${item.start}-${item.end}`).join(' / ') || '—'}
                    </span>
                  ),
                },
                { title: '每日工时', dataIndex: 'hours_per_day', width: 90, render: (v: number) => `${v} h` },
                { title: '节假日例外', dataIndex: 'holidays', width: 130, render: (v: string[]) => v.length ? `${v.length} 天` : '—' },
                { title: '说明', dataIndex: 'description' },
              ]}
            />
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
              日历决定哪些时段算「有效工作时间」，同时影响 SLA 计时与排期推演；
              任务未显式绑定时按类型自动匹配（故障事件 → 7×24 值班，变更 → 夜间维护窗口，其余 → 标准工作日）。
            </Typography.Paragraph>
          </Card>
        ) : null}

        {workload.length > 0 ? (
          <Card size="small" title="负责人工作负载" style={{ marginTop: 16 }}>
            <Table<TaskWorkload>
              rowKey="assignee"
              size="small"
              pagination={false}
              dataSource={workload}
              columns={[
                { title: '负责人', dataIndex: 'assignee', width: 140 },
                { title: '总数', dataIndex: 'total', width: 70 },
                { title: '进行中', dataIndex: 'in_progress', width: 80 },
                { title: '阻塞', dataIndex: 'blocked', width: 70 },
                { title: '已完成', dataIndex: 'done', width: 80 },
                {
                  title: '平均进度', dataIndex: 'average_progress', width: 160,
                  render: (value: number) => <Progress percent={value} size="small" style={{ marginBottom: 0 }} />,
                },
                {
                  title: '已逾期', dataIndex: 'overdue', width: 80,
                  render: (value: number) => (value > 0
                    ? <span style={{ color: '#cf1322' }}>{value}</span>
                    : <span style={{ color: '#888' }}>0</span>),
                },
              ]}
            />
          </Card>
        ) : null}

        {policies.length > 0 ? (
          <Card size="small" title="SLA 策略（按优先级）" style={{ marginTop: 16 }}>
            <Table<SlaPolicy>
              rowKey="priority"
              size="small"
              pagination={false}
              dataSource={policies}
              columns={[
                { title: '级别', dataIndex: 'label', width: 110 },
                {
                  title: '响应时限', dataIndex: 'response_minutes', width: 130,
                  render: (value: number) => formatMinutes(value),
                },
                {
                  title: '解决时限', dataIndex: 'resolution_minutes', width: 130,
                  render: (value: number) => formatMinutes(value),
                },
                {
                  title: '计时口径', dataIndex: 'business_hours_only', width: 110,
                  render: (value: boolean) => (value ? '工作时段' : '自然时间'),
                },
                { title: '说明', dataIndex: 'description' },
              ]}
            />
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
              策略可通过 <code>{'PUT /api/v1/tasks/sla-policies/{priority}'}</code> 调整；
              阻塞状态下 SLA 计时自动暂停，解除阻塞后继续累计。
              </Typography.Paragraph>
            </Card>
          ) : null}
          </>
        ) : null}
      </Card>

      {isMobile && (
        <>
          <Button
            type="primary"
            shape="circle"
            icon={<PlusOutlined />}
            className="task-mobile-fab"
            aria-label="新建任务"
            onClick={() => { setEditing(null); setFormOpen(true) }}
          />
          <Drawer
            title="筛选任务"
            placement="bottom"
            height="82vh"
            open={filterOpen}
            onClose={() => setFilterOpen(false)}
            extra={
              <Space>
                <Button onClick={resetFilters}>重置</Button>
                <Button type="primary" onClick={() => setFilterOpen(false)}>查看结果</Button>
              </Space>
            }
          >
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <Select
                placeholder="状态" allowClear style={{ width: '100%' }}
                options={TASK_STATUS_OPTIONS} value={statusFilter}
                onChange={(value) => setStatusFilter(value as TaskStatus | undefined)}
                disabled={savedView === 'blocked'}
              />
              <Select
                placeholder="优先级" allowClear style={{ width: '100%' }}
                options={TASK_PRIORITY_OPTIONS} value={priorityFilter}
                onChange={(value) => setPriorityFilter(value as never)}
              />
              <Select
                placeholder="任务类型" allowClear style={{ width: '100%' }}
                options={TASK_TYPE_OPTIONS} value={typeFilter}
                onChange={(value) => setTypeFilter(value as never)}
              />
              <Select
                placeholder="SLA 状态" allowClear style={{ width: '100%' }}
                options={SLA_STATUS_OPTIONS} value={slaFilter}
                onChange={(value) => setSlaFilter(value as never)}
                disabled={savedView === 'warning' || savedView === 'breached'}
              />
              <Select
                placeholder="排期健康度" allowClear style={{ width: '100%' }}
                options={SCHEDULE_HEALTH_OPTIONS} value={healthFilter}
                onChange={(value) => setHealthFilter(value as never)}
                disabled={savedView === 'risk'}
              />
              <Input
                placeholder="负责人" allowClear style={{ width: '100%' }}
                value={assigneeFilter} onChange={(event) => setAssigneeFilter(event.target.value)}
                disabled={savedView === 'mine'}
              />
              <Input
                placeholder="任务分类" allowClear style={{ width: '100%' }}
                value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}
              />
              <Button icon={<BarsOutlined />} block onClick={() => void load()}>刷新数据</Button>
            </Space>
          </Drawer>
        </>
      )}

      <TaskFormModal
        open={formOpen}
        task={editing}
        saving={saving}
        candidates={tasks}
        matrix={matrix}
        calendars={calendars}
        isMobile={isMobile}
        onCancel={() => { setFormOpen(false); setEditing(null) }}
        onSubmit={submitForm}
      />

      <TaskDetailDrawer
        open={detailOpen}
        task={detail}
        saving={saving}
        isMobile={isMobile}
        transitions={workflow?.transitions ?? {}}
        candidates={tasks}
        onClose={() => setDetailOpen(false)}
        onEdit={(task) => { setEditing(task); setFormOpen(true) }}
        onDelete={removeTask}
        onProgress={pushProgress}
        onOpenTask={(id) => void openDetail(id)}
        onAddDependency={addDependency}
        onRemoveDependency={removeDependency}
      />

      <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 12 }}>
        提示：看板中点击任务卡片可查看详情并推进进度；状态流转受矩阵约束（非法流转会被拦截）；
        标记「已完成」时若未指定进度会自动补齐为 100%；影响面与紧急度会按 ITIL 矩阵推导优先级。
        <Tooltip title="SLA 状态：ok 正常 / warning 临近超时 / breached 已超期 / met 已达成">
          <span style={{ marginLeft: 8, cursor: 'help' }}>SLA 状态说明</span>
        </Tooltip>
      </Typography.Paragraph>
    </div>
  )
}
