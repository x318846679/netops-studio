import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Col, DatePicker, Empty, Form, Input, InputNumber,
  Modal, Row, Select, Space, Spin, Statistic, Switch, Table, Tag, Tooltip, Typography, message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { CalendarOutlined, DeleteOutlined, EditOutlined, LeftOutlined, PlusOutlined, RightOutlined } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import { checkinsApi } from '@/api/checkins'
import { apiErrorMessage } from '@/api/client'
import type {
  CheckinCalendar, CheckinCalendarDay, CheckinFrequency, PeriodicTask, PeriodicTaskPayload,
} from '@/types/checkins'

const WEEKDAY_OPTIONS = [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' },
  { value: 7, label: '周日' },
]
const WEEKDAY_NAMES = ['', '周一', '周二', '周三', '周四', '周五', '周六', '周日']
const FREQUENCY_OPTIONS: Array<{ value: CheckinFrequency; label: string }> = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周（选择星期）' },
  { value: 'monthly', label: '每月（选择日期）' },
]

const CELL = 13
const GAP = 3

function parseDate(value: string): Date {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(year, month - 1, day)
}

function formatDate(value: Date): string {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function scheduleText(task: PeriodicTask): string {
  let base = '每天'
  if (task.frequency === 'weekly') {
    base = `每周 ${task.weekdays.map((d) => WEEKDAY_NAMES[d]?.replace('周', '') ?? d).join('、')}`
  } else if (task.frequency === 'monthly') {
    base = `每月 ${task.month_day ?? '-'} 日（无该日按月末）`
  }
  return `${base} · ${task.start_date} 起${task.end_date ? ` 至 ${task.end_date}` : ''}`
}

function cellColor(day: CheckinCalendarDay | undefined): string {
  if (!day || !day.expected) return '#ebedf0'
  if (day.checked_count >= day.expected_count) return '#39d353'
  if (day.missed) return '#ff4d4f'
  if (day.future) return '#bae0ff'
  return '#ebedf0'
}

function CheckinHeatmap({
  calendar, tasks, toggleable, onToggleDate,
}: {
  calendar: CheckinCalendar
  tasks: PeriodicTask[]
  toggleable: boolean
  onToggleDate: (date: string, checked: boolean) => void
}) {
  const dayMap = useMemo(() => {
    const map = new Map<string, CheckinCalendarDay>()
    calendar.days.forEach((day) => map.set(day.date, day))
    return map
  }, [calendar])
  const taskMap = useMemo(() => new Map(tasks.map((task) => [task.id, task])), [tasks])

  const { weeks, monthLabels } = useMemo(() => {
    const startDate = parseDate(calendar.start_date)
    const endDate = parseDate(calendar.end_date)
    const gridStart = new Date(startDate)
    gridStart.setDate(gridStart.getDate() - gridStart.getDay())
    const columns: Date[][] = []
    const cursor = new Date(gridStart)
    while (cursor <= endDate) {
      const week: Date[] = []
      for (let i = 0; i < 7; i += 1) {
        week.push(new Date(cursor))
        cursor.setDate(cursor.getDate() + 1)
      }
      columns.push(week)
    }
    const labels = new Map<number, string>()
    let lastMonth = -1
    columns.forEach((week, index) => {
      const visible = week.filter((d) => d >= startDate && d <= endDate)
      if (!visible.length) return
      const firstOfMonth = visible.find((d) => d.getDate() === 1)
      const month = (firstOfMonth ?? visible[0]).getMonth()
      if (month !== lastMonth) {
        labels.set(index, `${month + 1}月`)
        lastMonth = month
      }
    })
    return { weeks: columns, monthLabels: labels }
  }, [calendar])

  return (
    <div style={{ overflowX: 'auto', paddingBottom: 4 }}>
      <div style={{ display: 'inline-block', minWidth: 'max-content' }}>
        <div style={{ display: 'flex', gap: GAP, marginLeft: 27, height: 18 }}>
          {weeks.map((_, index) => (
            <div key={index} style={{ width: CELL, position: 'relative' }}>
              {monthLabels.has(index) && (
                <span style={{ position: 'absolute', left: 0, top: 0, fontSize: 11, color: '#8c8c8c', whiteSpace: 'nowrap' }}>
                  {monthLabels.get(index)}
                </span>
              )}
            </div>
          ))}
        </div>
        <div style={{ display: 'flex' }}>
          <div style={{ display: 'grid', gridTemplateRows: `repeat(7, ${CELL}px)`, rowGap: GAP, width: 24, marginRight: 3 }}>
            {['日', '一', '二', '三', '四', '五', '六'].map((label, index) => (
              <div key={label} style={{ fontSize: 10, lineHeight: `${CELL}px`, color: '#8c8c8c' }}>
                {(index === 1 || index === 3 || index === 5) ? label : ''}
              </div>
            ))}
          </div>
          <div style={{ display: 'flex', gap: GAP }}>
            {weeks.map((week, weekIndex) => (
              <div key={weekIndex} style={{ display: 'grid', gridTemplateRows: `repeat(7, ${CELL}px)`, rowGap: GAP }}>
                {week.map((date) => {
                  const key = formatDate(date)
                  const inRange = key >= calendar.start_date && key <= calendar.end_date
                  const day = dayMap.get(key)
                  if (!inRange) {
                    return <div key={key} style={{ width: CELL, height: CELL, borderRadius: 2 }} />
                  }
                  const canToggle = toggleable && !!day?.expected && !day.future
                  const checked = !!day && day.expected_count > 0 && day.checked_count >= day.expected_count
                  const title = (
                    <div>
                      <div style={{ fontWeight: 600 }}>{key}</div>
                      {day?.expected ? day.task_ids.map((id) => {
                        const task = taskMap.get(id)
                        const done = day.checked_task_ids.includes(id)
                        return (
                          <div key={id} style={{ fontSize: 12 }}>
                            {done ? '✓ 已打卡' : '✗ 未打卡'} · {task?.name ?? `任务 #${id}`}
                          </div>
                        )
                      }) : <div style={{ fontSize: 12 }}>无需打卡</div>}
                    </div>
                  )
                  return (
                    <Tooltip key={key} title={title} mouseEnterDelay={0.05}>
                      <div
                        onClick={canToggle && day ? () => onToggleDate(key, checked) : undefined}
                        style={{
                          width: CELL, height: CELL, borderRadius: 2,
                          background: cellColor(day),
                          border: day?.future && day.expected ? '1px solid #91caff' : '1px solid transparent',
                          cursor: canToggle ? 'pointer' : 'default',
                        }}
                      />
                    </Tooltip>
                  )
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

function LegendItem({ color, label, border }: { color: string; label: string; border?: string }) {
  return (
    <Space size={4}>
      <span style={{ display: 'inline-block', width: 12, height: 12, borderRadius: 2, background: color, border: border ?? '1px solid transparent' }} />
      <span style={{ fontSize: 12, color: '#8c8c8c' }}>{label}</span>
    </Space>
  )
}

export default function Checkins() {
  const [tasks, setTasks] = useState<PeriodicTask[]>([])
  const [calendar, setCalendar] = useState<CheckinCalendar | null>(null)
  const [calendarTaskId, setCalendarTaskId] = useState<number | undefined>(undefined)
  const [windowEnd, setWindowEnd] = useState<Dayjs>(() => dayjs().startOf('day'))
  const [calendarLoading, setCalendarLoading] = useState(false)
  const [busyTaskId, setBusyTaskId] = useState<number | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<PeriodicTask | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()
  const frequency = Form.useWatch('frequency', form) as CheckinFrequency | undefined

  const todayStart = dayjs().startOf('day')

  const loadTasks = useCallback(async () => {
    try {
      setTasks(await checkinsApi.tasks())
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }, [])

  const loadCalendar = useCallback(async () => {
    setCalendarLoading(true)
    try {
      const end = windowEnd.format('YYYY-MM-DD')
      const start = windowEnd.subtract(364, 'day').format('YYYY-MM-DD')
      setCalendar(await checkinsApi.calendar({
        task_id: calendarTaskId, start_date: start, end_date: end,
      }))
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setCalendarLoading(false)
    }
  }, [calendarTaskId, windowEnd])

  useEffect(() => { void loadTasks() }, [loadTasks])
  useEffect(() => { void loadCalendar() }, [loadCalendar])

  const refreshAll = async () => {
    await Promise.all([loadTasks(), loadCalendar()])
  }

  const dueTodayTasks = tasks.filter((task) => task.due_today)
  const checkedTodayCount = dueTodayTasks.filter((task) => task.checked_today).length
  const missedTodayCount = dueTodayTasks.length - checkedTodayCount

  const toggleToday = async (task: PeriodicTask) => {
    setBusyTaskId(task.id)
    try {
      if (task.checked_today) {
        await checkinsApi.uncheckin(task.id)
        message.success(`已取消「${task.name}」今日打卡`)
      } else {
        await checkinsApi.checkin(task.id)
        message.success(`「${task.name}」今日已打卡`)
      }
      await refreshAll()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusyTaskId(null)
    }
  }

  const toggleDate = async (date: string, checked: boolean) => {
    if (!calendarTaskId || busyTaskId !== null) return
    setBusyTaskId(calendarTaskId)
    try {
      if (checked) {
        await checkinsApi.uncheckin(calendarTaskId, date)
        message.success(`已取消 ${date} 打卡`)
      } else {
        await checkinsApi.checkin(calendarTaskId, { checkin_date: date })
        message.success(`${date} 已补打卡`)
      }
      await refreshAll()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setBusyTaskId(null)
    }
  }

  const openForm = (task: PeriodicTask | null) => {
    setEditing(task)
    if (task) {
      form.setFieldsValue({
        name: task.name,
        description: task.description,
        frequency: task.frequency,
        weekdays: task.weekdays,
        month_day: task.month_day ?? 1,
        start_date: dayjs(task.start_date),
        end_date: task.end_date ? dayjs(task.end_date) : null,
        enabled: task.enabled,
      })
    } else {
      form.resetFields()
      form.setFieldsValue({
        frequency: 'daily', weekdays: [], month_day: 1,
        start_date: dayjs().startOf('day'), end_date: null, enabled: true,
      })
    }
    setFormOpen(true)
  }

  const submit = async () => {
    let values: Record<string, any>
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const payload: PeriodicTaskPayload = {
      name: String(values.name ?? '').trim(),
      description: values.description ? String(values.description) : null,
      frequency: values.frequency,
      weekdays: values.frequency === 'weekly' ? (values.weekdays ?? []) : [],
      month_day: values.frequency === 'monthly' ? values.month_day : null,
      start_date: (values.start_date as Dayjs).format('YYYY-MM-DD'),
      end_date: values.end_date ? (values.end_date as Dayjs).format('YYYY-MM-DD') : null,
      enabled: values.enabled !== false,
    }
    setSaving(true)
    try {
      if (editing) {
        await checkinsApi.updateTask(editing.id, payload)
        message.success('周期任务已更新')
        setFormOpen(false)
        await refreshAll()
      } else {
        const created = await checkinsApi.createTask(payload)
        message.success('周期任务已创建')
        setFormOpen(false)
        setCalendarTaskId(created.id)
        await loadTasks()
      }
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const deleteTask = (task: PeriodicTask) => {
    Modal.confirm({
      title: `确认删除周期任务「${task.name}」？`,
      content: '该任务的打卡记录会一并删除，且不可恢复。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await checkinsApi.deleteTask(task.id)
          message.success('周期任务已删除')
          if (calendarTaskId === task.id) {
            setCalendarTaskId(undefined)
          } else {
            await loadCalendar()
          }
          await loadTasks()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const columns: ColumnsType<PeriodicTask> = [
    {
      title: '任务名称', dataIndex: 'name', key: 'name',
      render: (value: string, row: PeriodicTask) => (
        <div>
          <Typography.Text strong>{value}</Typography.Text>
          {row.description && <div style={{ fontSize: 12, color: '#8c8c8c' }}>{row.description}</div>}
        </div>
      ),
    },
    { title: '周期计划', key: 'schedule', render: (_: unknown, row: PeriodicTask) => scheduleText(row) },
    {
      title: '状态', dataIndex: 'enabled', key: 'enabled', width: 90,
      render: (value: boolean) => <Tag color={value ? 'success' : 'default'}>{value ? '启用' : '停用'}</Tag>,
    },
    {
      title: '今日', key: 'today', width: 130,
      render: (_: unknown, row: PeriodicTask) => {
        if (!row.due_today) return <span style={{ color: '#8c8c8c' }}>今日无需打卡</span>
        return row.checked_today
          ? <Tag color="success">已打卡</Tag>
          : <Tag color="error">未打卡</Tag>
      },
    },
    {
      title: '操作', key: 'actions', width: 180,
      render: (_: unknown, row: PeriodicTask) => (
        <Space size={0}>
          {row.due_today && (
            <Button
              type="link" size="small"
              loading={busyTaskId === row.id}
              onClick={() => void toggleToday(row)}
            >
              {row.checked_today ? '取消打卡' : '打卡'}
            </Button>
          )}
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openForm(row)}>编辑</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => deleteTask(row)}>删除</Button>
        </Space>
      ),
    },
  ]

  const canGoNext = windowEnd.isBefore(todayStart, 'day')

  return (
    <div>
      <Row align="middle" justify="space-between" gutter={[16, 8]} style={{ marginBottom: 12 }}>
        <Col>
          <Typography.Title level={4} style={{ margin: 0 }}>周期任务打卡</Typography.Title>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            按周期计划每日/每周/每月打卡，未完成打卡的日期按计划标红提醒
          </Typography.Text>
        </Col>
        <Col>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openForm(null)}>新建周期任务</Button>
        </Col>
      </Row>

      <Row gutter={[12, 12]} style={{ marginBottom: 12 }}>
        <Col xs={12} md={6}><Card size="small"><Statistic title="今日应打卡" value={dueTodayTasks.length} prefix={<CalendarOutlined />} /></Card></Col>
        <Col xs={12} md={6}><Card size="small"><Statistic title="今日已打卡" value={checkedTodayCount} valueStyle={{ color: '#389e0d' }} /></Card></Col>
        <Col xs={12} md={6}><Card size="small"><Statistic title="今日未打卡" value={missedTodayCount} valueStyle={{ color: missedTodayCount > 0 ? '#cf1322' : undefined }} /></Card></Col>
        <Col xs={12} md={6}>
          <Card size="small">
            <Statistic title="日历区间已打卡 / 未打卡" value={`${calendar?.total_checked ?? 0} / ${calendar?.total_missed ?? 0}`} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[12, 12]} align="top">
        <Col xs={24} xl={8}>
          <Card title="今日待打卡" size="small">
            {dueTodayTasks.length === 0 ? (
              <Empty description="今日没有需要打卡的周期任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : dueTodayTasks.map((task) => (
              <div key={task.id} style={{
                display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                gap: 8, padding: '8px 0', borderBottom: '1px solid #f0f0f0',
              }}>
                <div style={{ minWidth: 0 }}>
                  <Typography.Text strong ellipsis style={{ maxWidth: 180 }}>{task.name}</Typography.Text>
                  <div style={{ fontSize: 12, color: '#8c8c8c' }}>{scheduleText(task)}</div>
                </div>
                <Space size={4}>
                  <Tag color={task.checked_today ? 'success' : 'error'} style={{ marginInlineEnd: 0 }}>
                    {task.checked_today ? '已打卡' : '未打卡'}
                  </Tag>
                  <Button
                    size="small"
                    type={task.checked_today ? 'default' : 'primary'}
                    loading={busyTaskId === task.id}
                    onClick={() => void toggleToday(task)}
                  >
                    {task.checked_today ? '取消' : '打卡'}
                  </Button>
                </Space>
              </div>
            ))}
          </Card>
        </Col>
        <Col xs={24} xl={16}>
          <Card
            title="打卡日历"
            size="small"
            extra={(
              <Space wrap>
                <Select
                  allowClear
                  placeholder="全部周期任务（汇总）"
                  style={{ width: 200 }}
                  value={calendarTaskId}
                  onChange={(value) => setCalendarTaskId(value ?? undefined)}
                  options={tasks.map((task) => ({ value: task.id, label: task.name }))}
                />
                <Button size="small" icon={<LeftOutlined />} onClick={() => setWindowEnd((prev) => prev.subtract(364, 'day'))} />
                <Button size="small" disabled={!canGoNext} icon={<RightOutlined />} onClick={() => setWindowEnd((prev) => {
                  const next = prev.add(364, 'day')
                  return next.isAfter(todayStart, 'day') ? todayStart : next
                })} />
                <Button size="small" disabled={windowEnd.isSame(todayStart, 'day')} onClick={() => setWindowEnd(todayStart)}>回到今天</Button>
              </Space>
            )}
          >
            {calendarLoading ? (
              <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
            ) : calendar ? (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <span style={{ fontSize: 12, color: '#8c8c8c' }}>
                    区间：{calendar.start_date} ~ {calendar.end_date}
                    {calendar.task_id ? ' · 点击计划内历史日期可补打卡/取消打卡' : ' · 选择单个任务后可按日期补打卡'}
                  </span>
                  <Space size={12} wrap>
                    <LegendItem color="#39d353" label="已打卡" />
                    <LegendItem color="#ff4d4f" label="应打卡未打（标红）" />
                    <LegendItem color="#bae0ff" label="计划中（未来）" border="1px solid #91caff" />
                    <LegendItem color="#ebedf0" label="无需打卡" />
                  </Space>
                </div>
                <CheckinHeatmap
                  calendar={calendar}
                  tasks={tasks}
                  toggleable={calendarTaskId !== undefined}
                  onToggleDate={(date, checked) => void toggleDate(date, checked)}
                />
              </>
            ) : <Empty description="暂无日历数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </Card>
        </Col>
      </Row>

      <Card title="周期任务计划" size="small" style={{ marginTop: 12 }}>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="周期规则决定应打卡日期：每天 / 每周指定星期 / 每月指定日期（当月无该日时自动落到月末最后一天）；过去计划内未打卡的日期在日历中标红。"
        />
        <Table<PeriodicTask>
          rowKey="id"
          size="small"
          dataSource={tasks}
          columns={columns}
          pagination={false}
          scroll={{ x: 780 }}
          locale={{ emptyText: <Empty description="暂无周期任务，点击右上角「新建周期任务」开始" image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
        />
      </Card>

      <Modal
        title={editing ? `编辑周期任务 - ${editing.name}` : '新建周期任务'}
        open={formOpen}
        onCancel={() => setFormOpen(false)}
        onOk={() => void submit()}
        confirmLoading={saving}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
        width={560}
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="任务名称" rules={[{ required: true, whitespace: true, message: '请输入任务名称' }]}>
            <Input maxLength={128} placeholder="例如：每日机房巡检 / 每周备份检查" />
          </Form.Item>
          <Form.Item name="description" label="任务说明">
            <Input.TextArea rows={2} maxLength={2000} placeholder="可选：打卡内容或检查项说明" />
          </Form.Item>
          <Form.Item name="frequency" label="周期类型" rules={[{ required: true }]}>
            <Select options={FREQUENCY_OPTIONS} />
          </Form.Item>
          {frequency === 'weekly' && (
            <Form.Item name="weekdays" label="每周打卡日" rules={[{ required: true, message: '请选择至少一个星期' }]}>
              <Checkbox.Group options={WEEKDAY_OPTIONS} />
            </Form.Item>
          )}
          {frequency === 'monthly' && (
            <Form.Item
              name="month_day"
              label="每月打卡日"
              extra="若当月没有该日（如 2 月 31 日），按当月最后一天计算"
              rules={[{ required: true, message: '请输入每月打卡日' }]}
            >
              <InputNumber min={1} max={31} precision={0} style={{ width: '100%' }} />
            </Form.Item>
          )}
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="start_date" label="生效开始日期" rules={[{ required: true, message: '请选择开始日期' }]}>
                <DatePicker style={{ width: '100%' }} allowClear={false} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="end_date" label="生效结束日期（可选）">
                <DatePicker style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="enabled" label="启用任务" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
