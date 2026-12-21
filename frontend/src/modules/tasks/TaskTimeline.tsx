import { useMemo, useState } from 'react'
import { Empty, Segmented, Tag, Tooltip, Typography } from 'antd'
import {
  TASK_PRIORITY_META, TASK_STATUS_META, SCHEDULE_HEALTH_META,
} from '@/types/tasks'
import type { ScheduleHealth, WorkTask } from '@/types/tasks'

interface Props {
  tasks: WorkTask[]
  onOpen: (id: number) => void
  criticalIds?: number[]
  /** 依赖关系：task_id → 前置任务 id 列表，用于绘制依赖箭头 */
  dependencies?: Record<number, number[]>
}

type Scale = 'day' | 'week' | 'month'

const DAY = 24 * 60 * 60 * 1000
const WEEKDAY_LABEL = ['一', '二', '三', '四', '五', '六', '日']

/** 时间刻度：决定一行代表多少天 */
const SCALE_DAYS: Record<Scale, number> = { day: 1, week: 7, month: 30 }

function toTime(value: string | null): number | null {
  if (!value) return null
  const stamp = new Date(value).getTime()
  return Number.isNaN(stamp) ? null : stamp
}

function fmtFullDate(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
    date.getDate(),
  ).padStart(2, '0')}`
}

/**
 * 任务时间线（甘特视图）。
 *
 * 三件套（对标 Asana Timeline / Microsoft Project）：
 * 1. 今天竖线（today marker）——一眼看出当前处于计划区间何处
 * 2. 依赖箭头——从前置任务指向后继任务，直观暴露排期依赖
 * 3. 基线对比条——灰色为原始计划，彩色为当前计划，改期后偏差一眼可见
 *
 * 支持日/周/月三种时间刻度；缺少起始日期时退化为按截止日期单点展示。
 */
export default function TaskTimeline({
  tasks, onOpen, criticalIds = [], dependencies = {},
}: Props) {
  const [scale, setScale] = useState<Scale>('week')

  const rows = useMemo(() => {
    const items = tasks
      .map((task) => {
        const end = toTime(task.due_date)
        const start = toTime(task.start_date)
        if (end === null && start === null) return null
        const from = start ?? end!
        const to = end ?? start!
        return {
          task,
          from,
          to: Math.max(to, from + DAY * 0.5),
          baselineFrom: toTime(task.baseline_start_date),
          baselineTo: toTime(task.baseline_due_date),
        }
      })
      .filter((item): item is NonNullable<typeof item> => item !== null)

    if (items.length === 0) return { items: [], min: 0, span: 1, today: Date.now() }

    const min = Math.min(...items.map((item) => item.from))
    const max = Math.max(...items.map((item) => item.to))
    const span = Math.max(max - min, DAY)
    return { items, min, span, today: Date.now() }
  }, [tasks])

  /** 刻度刻度线：按当前刻度生成时间标尺 */
  const ticks = useMemo(() => {
    if (rows.items.length === 0) return []
    const step = SCALE_DAYS[scale] * DAY
    const list: { pos: number; label: string }[] = []
    const first = Math.floor(rows.min / step) * step
    for (let stamp = first; stamp <= rows.min + rows.span; stamp += step) {
      const date = new Date(stamp)
      const label = scale === 'day'
        ? `${date.getMonth() + 1}/${date.getDate()}`
        : scale === 'week'
          ? `${date.getMonth() + 1}/${date.getDate()} 周${WEEKDAY_LABEL[(date.getDay() + 6) % 7]}`
          : `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
      list.push({ pos: ((stamp - rows.min) / rows.span) * 100, label })
      if (list.length > 60) break
    }
    return list
  }, [rows, scale])

  if (rows.items.length === 0) {
    return (
      <Empty
        description="没有可用于时间线展示的任务（需设置起始日期或截止日期）"
        image={Empty.PRESENTED_IMAGE_SIMPLE}
      />
    )
  }

  const todayPos = ((rows.today - rows.min) / rows.span) * 100
  const showToday = todayPos >= 0 && todayPos <= 100

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          共 {rows.items.length} 个任务参与时间线展示；灰色条为原始计划基线，彩色条为当前计划
        </Typography.Text>
        <Segmented
          size="small"
          value={scale}
          onChange={(value) => setScale(value as Scale)}
          options={[
            { value: 'day', label: '日' },
            { value: 'week', label: '周' },
            { value: 'month', label: '月' },
          ]}
        />
      </div>

      <div style={{ overflowX: 'auto' }}>
        <div style={{ minWidth: 780, position: 'relative' }}>
          {/* 时间刻度 */}
          <div style={{ display: 'flex', gap: 12, marginBottom: 4 }}>
            <div style={{ width: 220, flexShrink: 0 }} />
            <div style={{ position: 'relative', flex: 1, height: 20 }}>
              {ticks.map((tick) => (
                <span
                  key={tick.pos}
                  style={{
                    position: 'absolute',
                    left: `${tick.pos}%`,
                    fontSize: 11,
                    color: '#888',
                    transform: 'translateX(-50%)',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {tick.label}
                </span>
              ))}
            </div>
            <div style={{ width: 150, flexShrink: 0 }} />
          </div>

          {rows.items.map(({ task, from, to, baselineFrom, baselineTo }) => {
            const left = ((from - rows.min) / rows.span) * 100
            const width = Math.max(((to - from) / rows.span) * 100, 1.5)
            const statusMeta = TASK_STATUS_META[task.status]
            const priorityMeta = TASK_PRIORITY_META[task.priority]
            const isCritical = criticalIds.includes(task.id)
            const barColor = task.status === 'done'
              ? '#52c41a'
              : task.status === 'blocked'
                ? '#cf1322'
                : task.priority === 'urgent'
                  ? '#fa541c'
                  : '#1668dc'

            // 基线条：原始计划位置（灰色细条）
            let baselineBar: React.ReactNode = null
            if (baselineFrom !== null && baselineTo !== null) {
              const bLeft = ((baselineFrom - rows.min) / rows.span) * 100
              const bWidth = Math.max(((baselineTo - baselineFrom) / rows.span) * 100, 1.5)
              baselineBar = (
                <div
                  style={{
                    position: 'absolute',
                    left: `${bLeft}%`,
                    width: `${bWidth}%`,
                    top: 0,
                    height: 26,
                    borderRadius: 4,
                    border: '1px dashed #bfbfbf',
                    background: 'rgba(191,191,191,0.18)',
                    pointerEvents: 'none',
                  }}
                />
              )
            }

            const healthMeta = task.health ? SCHEDULE_HEALTH_META[task.health as ScheduleHealth] : null
            const deps = dependencies[task.id] ?? []

            return (
              <div
                key={task.id}
                style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '6px 0' }}
              >
                <div style={{ width: 220, flexShrink: 0 }}>
                  <Tooltip title={task.title}>
                    <a
                      onClick={() => onOpen(task.id)}
                      style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                    >
                      {task.title}
                    </a>
                  </Tooltip>
                  <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                    {task.assignee ?? '未分配'}
                    {isCritical ? ' · 关键路径' : ''}
                    {task.is_milestone ? ' · 里程碑' : ''}
                  </Typography.Text>
                </div>
                <div style={{ position: 'relative', flex: 1, height: 26, background: '#f5f5f5', borderRadius: 4 }}>
                  {baselineBar}
                  {/* 依赖箭头：从前置任务位置指向本任务起点 */}
                  {deps.map((depId) => {
                    const depRow = rows.items.find((item) => item.task.id === depId)
                    if (!depRow) return null
                    const depRight = ((depRow.to - rows.min) / rows.span) * 100
                    const arrowLeft = Math.min(depRight, left)
                    const width = Math.abs(left - depRight)
                    if (width < 0.4) return null
                    return (
                      <Tooltip key={`${depId}-${task.id}`} title={`依赖：${depRow.task.title}`}>
                        <div
                          style={{
                            position: 'absolute',
                            left: `${arrowLeft}%`,
                            width: `${width}%`,
                            top: 12,
                            height: 2,
                            background: '#ffa940',
                            pointerEvents: 'none',
                          }}
                        />
                      </Tooltip>
                    )
                  })}
                  <Tooltip
                    title={`计划：${fmtFullDate(task.start_date)} → ${fmtFullDate(task.due_date)}`
                      + (task.baseline_due_date
                        ? `｜基线截止：${fmtFullDate(task.baseline_due_date)}`
                        : '')}
                  >
                    <div
                      onClick={() => onOpen(task.id)}
                      style={{
                        position: 'absolute',
                        left: `${left}%`,
                        width: `${width}%`,
                        top: 3,
                        height: 20,
                        background: task.is_milestone ? '#722ed1' : barColor,
                        borderRadius: task.is_milestone ? 10 : 4,
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: '#fff',
                        fontSize: 11,
                      }}
                    >
                      {task.is_milestone
                        ? '◆'
                        : width > 8 ? `${task.progress}%` : ''}
                    </div>
                  </Tooltip>
                </div>
                <div style={{ width: 150, flexShrink: 0, textAlign: 'right' }}>
                  <Space2 health={healthMeta} delayDays={task.delay_days} />
                  <div style={{ marginTop: 2 }}>
                    <Tag color={statusMeta.color} style={{ marginInlineEnd: 4 }}>{statusMeta.label}</Tag>
                    <Tag color={priorityMeta.color} style={{ marginInlineEnd: 0 }}>{priorityMeta.label}</Tag>
                  </div>
                </div>
              </div>
            )
          })}

          {/* 今天竖线：贯穿所有任务行 */}
          {showToday ? (
            <div
              style={{
                position: 'absolute',
                left: `calc(232px + ${todayPos}% * (100% - 232px - 162px) / 100)`,
                top: 20,
                bottom: 0,
                width: 2,
                background: '#f5222d',
                pointerEvents: 'none',
                zIndex: 2,
              }}
            />
          ) : null}
        </div>
      </div>

      <div style={{ marginTop: 12, display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12, color: '#888' }}>
        <span>
          <span style={{ display: 'inline-block', width: 10, height: 10, background: '#f5222d', marginRight: 4 }} />
          今天
        </span>
        <span>
          <span
            style={{
              display: 'inline-block', width: 14, height: 8, marginRight: 4,
              border: '1px dashed #bfbfbf', background: 'rgba(191,191,191,0.18)',
            }}
          />
          原始计划基线
        </span>
        <span>
          <span style={{ display: 'inline-block', width: 14, height: 2, background: '#ffa940', marginRight: 4 }} />
          依赖关系
        </span>
        <span>
          <span
            style={{
              display: 'inline-block', width: 10, height: 10, borderRadius: 5,
              background: '#722ed1', marginRight: 4,
            }}
          />
          里程碑
        </span>
      </div>
    </div>
  )
}

/** 健康度与预计延期天数标签 */
function Space2({ health, delayDays }: {
  health: { label: string; color: string } | null
  delayDays: number | null
}) {
  if (!health) return null
  const delay = delayDays && delayDays > 0 ? ` 延期${delayDays}天` : ''
  return (
    <Tag color={health.color} style={{ marginInlineEnd: 0, fontSize: 11 }}>
      {health.label}{delay}
    </Tag>
  )
}
