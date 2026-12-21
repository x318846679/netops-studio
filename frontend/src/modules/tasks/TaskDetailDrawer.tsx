import { useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Descriptions, Drawer, Empty, Input, Progress, Select, Slider, Space, Tag,
  Timeline, Typography,
} from 'antd'
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import {
  TASK_ENTRY_TYPE_META, TASK_PRIORITY_META, TASK_STATUS_META, TASK_TYPE_META,
  DEP_TYPE_META, SCHEDULE_HEALTH_META, formatMinutes, splitTaskDescriptions,
} from '@/types/tasks'
import type { TaskDetail, TaskStatus, WorkTask } from '@/types/tasks'
import SlaBadge from './SlaBadge'

interface Props {
  open: boolean
  task: TaskDetail | null
  saving: boolean
  isMobile?: boolean
  /** 合法状态流转矩阵：当前状态 → 可流转的目标状态 */
  transitions: Partial<Record<TaskStatus, TaskStatus[]>>
  /** 可选父任务候选（用于新增子任务） */
  candidates: WorkTask[]
  onClose: () => void
  onEdit: (task: TaskDetail) => void
  onDelete: (task: TaskDetail) => void
  onProgress: (id: number, payload: Record<string, unknown>) => void
  onOpenTask: (id: number) => void
  onAddDependency: (id: number, dependsOnId: number) => void
  onRemoveDependency: (dependencyId: number) => void
}

function formatTime(value: string | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

export default function TaskDetailDrawer({
  open, task, saving, isMobile, transitions, candidates, onClose, onEdit, onDelete,
  onProgress, onOpenTask, onAddDependency, onRemoveDependency,
}: Props) {
  const [progress, setProgress] = useState(0)
  const [status, setStatus] = useState<TaskStatus>('pending')
  const [note, setNote] = useState('')
  const [blockedReason, setBlockedReason] = useState('')
  const [depTarget, setDepTarget] = useState<number | undefined>(undefined)

  const drawerPlacement = isMobile ? 'bottom' : 'right'
  const drawerWidth = isMobile ? '100%' : 760
  const drawerHeight = isMobile ? '100vh' : undefined
  const fullSpan = isMobile ? 1 : 2

  useEffect(() => {
    if (!task) return
    setProgress(task.progress)
    setStatus(task.status)
    setNote('')
    setBlockedReason(task.blocked_reason ?? '')
    setDepTarget(undefined)
  }, [task])

  const statusOptions = useMemo(() => {
    const current = task?.status ?? 'pending'
    const allowed = transitions[current] ?? []
    // 当前状态必须出现在选项中，否则 Select 找不到匹配项会直接回退显示原始值
    const list = allowed.length ? Array.from(new Set([current, ...allowed])) : [current]
    return list.map((value) => ({ value, label: TASK_STATUS_META[value].label }))
  }, [transitions, task?.status])

  const dependencyOptions = useMemo(
    () => candidates
      .filter((item) => item.id !== task?.id)
      .map((item) => ({ value: item.id, label: item.title })),
    [candidates, task],
  )

  if (!task) {
    return (
      <Drawer
        open={open}
        onClose={onClose}
        title="任务详情"
        className={isMobile ? 'task-mobile-drawer' : undefined}
        placement={drawerPlacement}
        width={drawerWidth}
        height={drawerHeight}
      />
    )
  }

  const statusMeta = TASK_STATUS_META[task.status]
  const priorityMeta = TASK_PRIORITY_META[task.priority]
  const typeMeta = TASK_TYPE_META[task.task_type] ?? TASK_TYPE_META.task
  const overdue = task.due_date
    ? new Date(task.due_date).getTime() < Date.now() && task.status !== 'done'
    : false
  const sla = task.sla
  const schedule = task.schedule
  const healthMeta = task.health ? SCHEDULE_HEALTH_META[task.health] : null

  const submitProgress = () => {
    const payload: Record<string, unknown> = { progress, note: note.trim() ? note : null }
    if (status !== task.status) payload.status = status
    if (status === 'blocked') payload.blocked_reason = blockedReason.trim() ? blockedReason : null
    onProgress(task.id, payload)
    setNote('')
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      className={isMobile ? 'task-mobile-drawer' : undefined}
      placement={drawerPlacement}
      width={drawerWidth}
      height={drawerHeight}
      title={
        <Space wrap>
          <span>{task.title}</span>
          <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
          <Tag color={priorityMeta.color}>{priorityMeta.label}</Tag>
          <Tag color={typeMeta.color}>{typeMeta.label}</Tag>
          <SlaBadge status={task.sla_status} />
          {task.is_milestone ? <Tag color="purple">里程碑</Tag> : null}
          {healthMeta ? <Tag color={healthMeta.color}>{healthMeta.label}</Tag> : null}
          {task.on_critical_path ? <Tag color="gold">关键路径</Tag> : null}
        </Space>
      }
      extra={
        <Space size={isMobile ? 4 : 8}>
          <Button
            size={isMobile ? 'middle' : 'small'}
            icon={<EditOutlined />}
            onClick={() => onEdit(task)}
          >
            编辑
          </Button>
          <Button
            size={isMobile ? 'middle' : 'small'}
            danger
            icon={<DeleteOutlined />}
            onClick={() => onDelete(task)}
          >
            删除
          </Button>
        </Space>
      }
    >
      <Descriptions size="small" column={fullSpan} bordered>
        <Descriptions.Item label="负责人">{task.assignee ?? '-'}</Descriptions.Item>
        <Descriptions.Item label="分类">{task.category ?? '-'}</Descriptions.Item>
        <Descriptions.Item label="起始日期">{task.start_date ?? '-'}</Descriptions.Item>
        <Descriptions.Item label="截止日期">
          {task.due_date ?? '-'}{overdue ? <Tag color="error" style={{ marginLeft: 6 }}>已逾期</Tag> : null}
        </Descriptions.Item>
        <Descriptions.Item label="当前进度">
          <Progress percent={task.progress} size="small" style={{ marginBottom: 0 }} />
        </Descriptions.Item>
        <Descriptions.Item label="估算 / 实际工时">
          {task.estimate_hours ?? '-'} / {task.spent_hours ?? '-'} 小时
        </Descriptions.Item>
        <Descriptions.Item label="影响面 / 紧急度">
          {task.impact ?? '-'} / {task.urgency ?? '-'}
        </Descriptions.Item>
        <Descriptions.Item label="标签">
          {task.labels.length
            ? task.labels.map((label) => <Tag key={label}>{label}</Tag>)
            : '-'}
        </Descriptions.Item>
        <Descriptions.Item label="创建时间">{formatTime(task.created_at)}</Descriptions.Item>
        <Descriptions.Item label="首次响应">{formatTime(task.first_responded_at)}</Descriptions.Item>
        <Descriptions.Item label="工期 / 日历">
          {task.is_milestone
            ? '里程碑（零工期）'
            : `${task.duration_days ?? '—'} 工作日 · ${task.schedule?.calendar_label ?? '—'}`}
        </Descriptions.Item>
        <Descriptions.Item label="实际开始 / 完成">
          {formatTime(task.actual_start_at)} / {formatTime(task.actual_end_at)}
        </Descriptions.Item>
        <Descriptions.Item label="基线截止 / 偏差" span={fullSpan}>
          {task.baseline_due_date ?? '—'}
          {task.baseline_variance_days != null && task.baseline_variance_days !== 0 ? (
            <Tag
              color={task.baseline_variance_days > 0 ? 'warning' : 'success'}
              style={{ marginLeft: 6 }}
            >
              {task.baseline_variance_days > 0 ? '推迟' : '提前'}
              {Math.abs(task.baseline_variance_days)} 天
            </Tag>
          ) : null}
        </Descriptions.Item>
        {task.description ? (
          <Descriptions.Item label="任务描述" span={fullSpan}>
            <div>
              {splitTaskDescriptions(task.description).map((part, index, parts) => (
                <div
                  key={`${index}-${part.slice(0, 12)}`}
                  style={{ whiteSpace: 'pre-wrap', marginBottom: index === parts.length - 1 ? 0 : 10 }}
                >
                  {part}
                </div>
              ))}
            </div>
          </Descriptions.Item>
        ) : null}
        {task.blocked_reason ? (
          <Descriptions.Item label="阻塞原因" span={fullSpan}>{task.blocked_reason}</Descriptions.Item>
        ) : null}
      </Descriptions>

      {/* ---- 排期面板：基线 / 健康度 / 依赖冲突 ---- */}
      {schedule ? (
        <div style={{ marginTop: 20 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>排期与依赖</div>
          <Descriptions size="small" column={fullSpan} bordered>
            <Descriptions.Item label="日程健康度">
              {healthMeta ? (
                <Tag color={healthMeta.color}>
                  {healthMeta.label}
                  {task.delay_days != null && task.delay_days > 0 ? ` · 预计延期 ${task.delay_days} 天` : ''}
                </Tag>
              ) : '—'}
            </Descriptions.Item>
            <Descriptions.Item label="预计完成日">
              {schedule.projected_end ?? '—'}
            </Descriptions.Item>
            <Descriptions.Item label="推算窗口" span={fullSpan}>
              {schedule.projected_start ?? '—'} → {schedule.projected_end ?? '—'}
              <span style={{ fontSize: 12, color: '#888', marginLeft: 8 }}>
                （按 {schedule.calendar_label} 顺延 {schedule.duration_days} 工作日）
              </span>
            </Descriptions.Item>
            <Descriptions.Item label="剩余工时" span={fullSpan}>
              {task.remaining_hours ?? '—'} 小时
            </Descriptions.Item>
          </Descriptions>
          {schedule.conflicts.length > 0 ? (
            <div style={{ marginTop: 10 }}>
              <Alert
                type="warning"
                showIcon
                message="排期依赖冲突"
                description={
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {schedule.conflicts.map((item) => <li key={item}>{item}</li>)}
                  </ul>
                }
              />
              <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 6, marginBottom: 0 }}>
                系统按「保留缓冲」策略处理：前置延期不会自动改写本任务的计划日期，请人工确认后再调整。
              </Typography.Paragraph>
            </div>
          ) : null}
        </div>
      ) : null}

      {sla ? (
        <div style={{ marginTop: 20 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>
            SLA 服务级协议
            <span style={{ fontSize: 12, color: '#888', marginLeft: 8, fontWeight: 400 }}>
              {sla.priority_label} · 计时口径：{sla.business_hours_only ? '工作时段' : '自然时间'}
              {sla.paused ? ' · 阻塞中已暂停计时' : ''}
            </span>
          </div>
          <Descriptions size="small" column={fullSpan} bordered>
            <Descriptions.Item label="响应时限">
              {formatMinutes(sla.response_elapsed_minutes)} / {formatMinutes(sla.response_minutes)}
              {sla.response_met === null ? '（未响应）' : sla.response_met ? '（已达成）' : '（已超期）'}
            </Descriptions.Item>
            <Descriptions.Item label="解决时限">
              {formatMinutes(sla.resolution_elapsed_minutes)} / {formatMinutes(sla.resolution_minutes)}
              {sla.resolution_met === null ? '（进行中）' : sla.resolution_met ? '（已达成）' : '（已超期）'}
            </Descriptions.Item>
          </Descriptions>
          <div style={{ marginTop: 10 }}>
            <div style={{ fontSize: 12, color: '#888', marginBottom: 4 }}>解决时限消耗</div>
            <Progress
              percent={Math.min(Math.round(sla.resolution_percent), 100)}
              status={sla.resolution_breached ? 'exception' : sla.status === 'met' ? 'success' : 'active'}
            />
          </div>
          {sla.paused_minutes > 0 ? (
            <div style={{ fontSize: 12, color: '#888' }}>
              阻塞期间累计暂停计时 {formatMinutes(sla.paused_minutes)}
            </div>
          ) : null}
        </div>
      ) : null}

      <div style={{ marginTop: 20 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>推进进度</div>
        <Space direction="vertical" style={{ width: '100%' }} size={12}>
          <div>
            <div style={{ fontSize: 12, color: '#888', marginBottom: 4 }}>当前进度：{progress}%</div>
            <Slider
              value={progress}
              onChange={setProgress}
              tooltip={{ open: false }}
              style={{ margin: isMobile ? '10px 8px 6px' : undefined }}
            />
          </div>
          <Space
            direction={isMobile ? 'vertical' : 'horizontal'}
            style={{ width: isMobile ? '100%' : undefined }}
          >
            <span style={{ fontSize: 12, color: '#888' }}>流转状态</span>
            <Select
              value={status}
              onChange={setStatus}
              options={statusOptions}
              size={isMobile ? 'large' : 'middle'}
              style={{ width: isMobile ? '100%' : 140 }}
              disabled={statusOptions.length <= 1}
            />
            {!isMobile ? (
              <span style={{ fontSize: 12, color: '#888' }}>
                仅允许流转到合法目标状态
              </span>
            ) : null}
          </Space>
          {status === 'blocked' ? (
            <Input.TextArea
              rows={isMobile ? 3 : 2}
              size={isMobile ? 'large' : 'middle'}
              value={blockedReason}
              onChange={(event) => setBlockedReason(event.target.value)}
              placeholder="阻塞原因（进入阻塞状态必填）"
            />
          ) : null}
          <Input.TextArea
            rows={isMobile ? 3 : 2}
            size={isMobile ? 'large' : 'middle'}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="进度说明 / 工作笔记（写入进度时间线）"
          />
          <Button
            type="primary"
            size={isMobile ? 'large' : 'middle'}
            block={isMobile}
            loading={saving}
            onClick={submitProgress}
          >
            记录进度
          </Button>
        </Space>
      </div>

      <div style={{ marginTop: 24 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>
          子任务
          <span style={{ fontSize: 12, color: '#888', marginLeft: 8, fontWeight: 400 }}>
            父任务进度按子任务均值自动汇总，全部完成时自动关闭
          </span>
        </div>
        {task.subtasks.length === 0 ? (
          <Empty description="暂无子任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {task.subtasks.map((child) => (
              <div
                key={child.id}
                style={{
                  border: '1px solid #f0f0f0',
                  borderRadius: 6,
                  padding: isMobile ? '12px' : '8px 12px',
                  cursor: 'pointer',
                  minHeight: isMobile ? 56 : undefined,
                }}
                onClick={() => onOpenTask(child.id)}
              >
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    gap: 8,
                    flexWrap: isMobile ? 'wrap' : 'nowrap',
                  }}
                >
                  <span>{child.title}</span>
                  <Space size={4}>
                    <Tag color={TASK_STATUS_META[child.status].color}>
                      {TASK_STATUS_META[child.status].label}
                    </Tag>
                    <Tag color={TASK_PRIORITY_META[child.priority].color}>
                      {TASK_PRIORITY_META[child.priority].label}
                    </Tag>
                  </Space>
                </div>
                <Progress percent={child.progress} size="small" style={{ marginBottom: 0 }} />
              </div>
            ))}
          </Space>
        )}
      </div>

      <div style={{ marginTop: 24 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>依赖关系</div>
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ fontSize: 12, color: '#888', marginBottom: 6 }}>前置依赖（需先完成）</div>
            {task.dependencies.length === 0 ? (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>无</Typography.Text>
            ) : (
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                {task.dependencies.map((dep) => (
                  <div
                    key={dep.id}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 8,
                      flexWrap: isMobile ? 'wrap' : 'nowrap',
                    }}
                  >
                    <a
                      onClick={() => onOpenTask(dep.depends_on_id)}
                      style={{ padding: isMobile ? '4px 0' : undefined }}
                    >
                      {dep.depends_on_title ?? `#${dep.depends_on_id}`}
                    </a>
                    <Space size={6} wrap>
                      <Tag style={{ fontSize: 11 }}>
                        {DEP_TYPE_META[dep.dep_type]?.short ?? dep.dep_type}
                        {dep.buffer_days > 0 ? ` +${dep.buffer_days}天` : ''}
                      </Tag>
                      {dep.depends_on_status ? (
                        <Tag color={TASK_STATUS_META[dep.depends_on_status].color}>
                          {TASK_STATUS_META[dep.depends_on_status].label}
                        </Tag>
                      ) : null}
                      <Button
                        size="small"
                        type="text"
                        danger
                        icon={<DeleteOutlined />}
                        onClick={() => onRemoveDependency(dep.id)}
                      />
                    </Space>
                  </div>
                ))}
              </Space>
            )}
          </div>

          <div>
            <div style={{ fontSize: 12, color: '#888', marginBottom: 6 }}>后置任务（等待本任务）</div>
            {task.dependents.length === 0 ? (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>无</Typography.Text>
            ) : (
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                {task.dependents.map((dep) => (
                  <a
                    key={dep.id}
                    onClick={() => onOpenTask(dep.task_id)}
                    style={{ padding: isMobile ? '4px 0' : undefined }}
                  >
                    {dep.depends_on_title ?? `#${dep.task_id}`}
                  </a>
                ))}
              </Space>
            )}
          </div>

          <Space.Compact style={{ width: isMobile ? '100%' : 380 }}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="选择前置依赖任务"
              value={depTarget}
              onChange={setDepTarget}
              options={dependencyOptions}
              size={isMobile ? 'large' : 'middle'}
              style={{ width: '100%' }}
            />
            <Button
              icon={<PlusOutlined />}
              size={isMobile ? 'large' : 'middle'}
              style={{ flexShrink: 0 }}
              disabled={!depTarget}
              onClick={() => {
                if (depTarget) {
                  onAddDependency(task.id, depTarget)
                  setDepTarget(undefined)
                }
              }}
            >
              添加依赖
            </Button>
          </Space.Compact>
        </Space>
      </div>

      <div style={{ marginTop: 24 }}>
        <div style={{ fontWeight: 600, marginBottom: 12 }}>进度时间线</div>
        {task.entries.length === 0 ? (
          <Empty description="暂无进度记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Timeline
            style={{ paddingTop: isMobile ? 6 : undefined }}
            items={[...task.entries].reverse().map((entry) => ({
              color: TASK_STATUS_META[entry.status]?.color === 'error'
                ? 'red'
                : TASK_STATUS_META[entry.status]?.color === 'success' ? 'green' : 'blue',
              children: (
                <div style={{ paddingBottom: isMobile ? 10 : 0 }}>
                  <Space size={8} wrap>
                    <Tag color={TASK_STATUS_META[entry.status]?.color}>
                      {TASK_STATUS_META[entry.status]?.label ?? entry.status}
                    </Tag>
                    <Tag color={TASK_ENTRY_TYPE_META[entry.entry_type]?.color}>
                      {TASK_ENTRY_TYPE_META[entry.entry_type]?.label ?? entry.entry_type}
                    </Tag>
                    <span style={{ fontSize: 12 }}>进度 {entry.progress}%</span>
                  </Space>
                  {entry.note ? <div style={{ marginTop: 4 }}>{entry.note}</div> : null}
                  <div style={{ marginTop: 2, fontSize: 12, color: '#888' }}>
                    {entry.operator ?? '系统'} · {formatTime(entry.created_at)}
                  </div>
                </div>
              ),
            }))}
          />
        )}
      </div>
    </Drawer>
  )
}
