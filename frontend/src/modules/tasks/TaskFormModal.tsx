import { useEffect, useMemo, useState } from 'react'
import type { CSSProperties } from 'react'
import { Button, Checkbox, Form, Input, InputNumber, Modal, Select, Space, Tooltip, message } from 'antd'
import { InfoCircleOutlined, PlusOutlined, RobotOutlined } from '@ant-design/icons'
import { tasksApi } from '@/api/tasks'
import { apiErrorMessage } from '@/api/client'
import {
  TASK_PRIORITY_META, TASK_PRIORITY_OPTIONS, TASK_STATUS_META, TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS, joinTaskDescriptions, splitTaskDescriptions,
} from '@/types/tasks'
import type { PriorityMatrix, TaskPriority, WorkTask, WorkingCalendar } from '@/types/tasks'

interface Props {
  open: boolean
  /** 传 null 表示新建 */
  task: WorkTask | null
  saving: boolean
  /** 可选父任务与前置依赖的候选项 */
  candidates: WorkTask[]
  matrix: PriorityMatrix | null
  /** 可选工作日历 */
  calendars: WorkingCalendar[]
  isMobile?: boolean
  onCancel: () => void
  onSubmit: (values: Record<string, unknown>) => void
}

export default function TaskFormModal({
  open, task, saving, candidates, matrix, calendars, isMobile = false, onCancel, onSubmit,
}: Props) {
  const [form] = Form.useForm()
  const impact = Form.useWatch('impact', form)
  const urgency = Form.useWatch('urgency', form)
  const status = Form.useWatch('status', form)
  const [aiText, setAiText] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiMessage, setAiMessage] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setAiText('')
    setAiMessage(null)
    if (task) {
      const descriptionParts = splitTaskDescriptions(task.description)
      form.setFieldsValue({
        title: task.title,
        descriptions: descriptionParts.length ? descriptionParts : [''],
        status: task.status,
        priority: task.priority,
        progress: task.progress,
        assignee: task.assignee ?? '',
        category: task.category ?? '',
        due_date: task.due_date ?? '',
        task_type: task.task_type,
        impact: task.impact,
        urgency: task.urgency,
        parent_id: task.parent_id,
        start_date: task.start_date ?? '',
        estimate_hours: task.estimate_hours,
        spent_hours: task.spent_hours,
        labels: task.labels ?? [],
        blocked_reason: task.blocked_reason ?? '',
        duration_days: task.duration_days ?? undefined,
        is_milestone: task.is_milestone ?? false,
        calendar_key: task.calendar_key ?? undefined,
      })
    } else {
      form.resetFields()
      form.setFieldsValue({
        status: 'pending',
        priority: 'medium',
        progress: 0,
        task_type: 'task',
        descriptions: [''],
        labels: [],
        is_milestone: false,
      })
    }
  }, [open, task, form])

  /** 按 ITIL 影响面×紧急度矩阵推导优先级 */
  const derivedPriority = useMemo<TaskPriority | null>(() => {
    if (!matrix || impact == null || urgency == null) return null
    return matrix.matrix[String(impact)]?.[String(urgency)] ?? null
  }, [matrix, impact, urgency])

  const impactOptions = useMemo(
    () => Object.entries(matrix?.impacts ?? {}).map(([value, label]) => ({ value: Number(value), label })),
    [matrix],
  )
  const urgencyOptions = useMemo(
    () => Object.entries(matrix?.urgencies ?? {}).map(([value, label]) => ({ value: Number(value), label })),
    [matrix],
  )

  const parentOptions = useMemo(
    () => candidates
      .filter((item) => item.id !== task?.id && !item.parent_id)
      .map((item) => ({ value: item.id, label: `${item.title}（${TASK_STATUS_META[item.status].label}）` })),
    [candidates, task],
  )
  const dependencyOptions = useMemo(
    () => candidates
      .filter((item) => item.id !== task?.id)
      .map((item) => ({ value: item.id, label: item.title })),
    [candidates, task],
  )

  const gridStyle: CSSProperties = isMobile
    ? { display: 'grid', gridTemplateColumns: '1fr', gap: 12 }
    : { display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }
  const twoColumnStyle: CSSProperties = isMobile
    ? { display: 'grid', gridTemplateColumns: '1fr', gap: 12 }
    : { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }

  const applyAiDraft = async () => {
    const text = aiText.trim()
    if (!text) {
      message.info('请输入一句话描述，例如：三楼会议室投影故障，影响下午培训')
      return
    }
    setAiLoading(true)
    try {
      const draft = await tasksApi.aiDraft(text)
      form.setFieldsValue({
        title: draft.title,
        descriptions: draft.description ? [draft.description] : [''],
        task_type: draft.task_type,
        priority: draft.priority,
        impact: draft.impact ?? undefined,
        urgency: draft.urgency ?? undefined,
        estimate_hours: draft.estimate_hours ?? undefined,
        duration_days: draft.duration_days ?? undefined,
        labels: draft.labels ?? [],
        category: draft.category ?? '',
      })
      const label = draft.source === 'ai' ? 'AI' : '规则'
      setAiMessage(`${label}草稿已填入：${draft.explanation}（置信度 ${Math.round(draft.confidence * 100)}%）`)
      message.success(`${label}草稿已填入，请核对后保存`)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setAiLoading(false)
    }
  }

  const submit = async () => {
    const values = await form.validateFields()
    const description = joinTaskDescriptions(values.descriptions)
    if (description && description.length > 4000) {
      message.error('任务描述总长度不能超过 4000 字')
      return
    }
    const payload: Record<string, unknown> = {
      title: values.title,
      description,
      status: values.status,
      priority: values.priority,
      progress: values.progress ?? 0,
      assignee: values.assignee?.trim() ? values.assignee : null,
      category: values.category?.trim() ? values.category : null,
      due_date: values.due_date || null,
      task_type: values.task_type ?? 'task',
      impact: values.impact ?? null,
      urgency: values.urgency ?? null,
      parent_id: values.parent_id ?? null,
      start_date: values.start_date || null,
      estimate_hours: values.estimate_hours ?? null,
      spent_hours: values.spent_hours ?? null,
      labels: values.labels ?? [],
      blocked_reason: values.blocked_reason?.trim() ? values.blocked_reason : null,
      duration_days: values.is_milestone ? 0 : (values.duration_days ?? null),
      is_milestone: Boolean(values.is_milestone),
      calendar_key: values.calendar_key ?? null,
    }
    onSubmit(payload)
  }

  return (
    <Modal
      title={task ? `编辑任务 · ${task.title}` : '新建 IT 项目任务'}
      open={open}
      onCancel={onCancel}
      onOk={submit}
      confirmLoading={saving}
      okText="保存"
      cancelText="取消"
      width={isMobile ? 'calc(100vw - 16px)' : 760}
      style={isMobile ? { top: 16, maxWidth: '100vw' } : undefined}
      destroyOnHidden
    >
      <Form
        form={form}
        layout="vertical"
        className={isMobile ? 'task-mobile-form' : undefined}
        style={{ marginTop: 12 }}
      >
        {!task ? (
          <div style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', gap: 8 }}>
              <Input
                value={aiText}
                onChange={(event) => setAiText(event.target.value)}
                placeholder="AI 一句话建任务：核心交换机固件升级，影响业务，明天完成"
                allowClear
              />
              <Button icon={<RobotOutlined />} loading={aiLoading} onClick={() => void applyAiDraft()}>
                AI 生成
              </Button>
            </div>
            {aiMessage ? (
              <div style={{ fontSize: 12, color: '#888', marginTop: 6 }}>{aiMessage}</div>
            ) : null}
          </div>
        ) : null}
        <Form.Item name="title" label="任务标题" rules={[{ required: true, message: '请输入任务标题' }]}>
          <Input placeholder="例如：核心交换机固件升级" />
        </Form.Item>
        <Form.Item
          label="任务描述"
          extra="可添加多段描述，保存后在任务详情中分段显示（不对外公开）"
        >
          <Form.List name="descriptions">
            {(fields, { add, remove }, { errors }) => (
              <div>
                {fields.map((field, index) => (
                  <Space key={field.key} align="baseline" style={{ display: 'flex', marginBottom: 8 }}>
                    <Form.Item {...field} style={{ flex: 1, marginBottom: 0 }}>
                      <Input.TextArea
                        rows={2}
                        placeholder={index === 0
                          ? '任务背景、处理方案、验收标准等'
                          : `补充说明 ${index + 1}`}
                      />
                    </Form.Item>
                    <Button
                      type="text"
                      danger
                      disabled={fields.length <= 1}
                      onClick={() => remove(field.name)}
                    >
                      删除
                    </Button>
                  </Space>
                ))}
                <Button type="dashed" block icon={<PlusOutlined />} onClick={() => add('')}>
                  添加描述
                </Button>
                <Form.ErrorList errors={errors} />
              </div>
            )}
          </Form.List>
        </Form.Item>

        <div style={gridStyle}>
          <Form.Item name="task_type" label="任务类型">
            <Select options={TASK_TYPE_OPTIONS} />
          </Form.Item>
          <Form.Item
            name="impact"
            label={
              <span>
                影响面{' '}
                <Tooltip title="ITIL 影响面维度：数值越大影响越广，与紧急度共同决定优先级">
                  <InfoCircleOutlined />
                </Tooltip>
              </span>
            }
          >
            <Select allowClear placeholder="未评估" options={impactOptions} />
          </Form.Item>
          <Form.Item
            name="urgency"
            label={
              <span>
                紧急度{' '}
                <Tooltip title="ITIL 紧急度维度：数值越大越紧急，与影响面共同决定优先级">
                  <InfoCircleOutlined />
                </Tooltip>
              </span>
            }
          >
            <Select allowClear placeholder="未评估" options={urgencyOptions} />
          </Form.Item>
        </div>

        <Form.Item
          name="priority"
          label="优先级"
          extra={
            derivedPriority
              ? `按影响面 × 紧急度矩阵推导为「${TASK_PRIORITY_META[derivedPriority].label}」，可直接覆盖`
              : '未选择影响面/紧急度时按此处取值'
          }
        >
          <Select options={TASK_PRIORITY_OPTIONS} />
        </Form.Item>

        <div style={gridStyle}>
          <Form.Item name="status" label="状态" rules={[{ required: true }]}>
            <Select options={TASK_STATUS_OPTIONS} />
          </Form.Item>
          <Form.Item name="progress" label="进度 (%)" rules={[{ required: true }]}>
            <InputNumber min={0} max={100} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="assignee" label="负责人">
            <Input placeholder="例如：张三" />
          </Form.Item>
        </div>

        {status === 'blocked' ? (
          <Form.Item
            name="blocked_reason"
            label="阻塞原因"
            rules={[{ required: true, message: '进入阻塞状态必须填写阻塞原因' }]}
          >
            <Input.TextArea rows={2} placeholder="例如：等待第三方厂商备件到货" />
          </Form.Item>
        ) : null}

        <div style={gridStyle}>
          <Form.Item name="category" label="任务分类">
            <Input placeholder="例如：网络运维" />
          </Form.Item>
          <Form.Item name="start_date" label="起始日期">
            <Input type="date" />
          </Form.Item>
          <Form.Item name="due_date" label="截止日期">
            <Input type="date" />
          </Form.Item>
        </div>

        <div style={gridStyle}>
          <Form.Item name="estimate_hours" label="估算工时 (小时)">
            <InputNumber min={0} max={100000} step={0.5} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="spent_hours" label="实际耗时 (小时)">
            <InputNumber min={0} max={100000} step={0.5} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="duration_days"
            label={
              <span>
                工期 (工作日)
                <Tooltip title="工期是任务在日历上占用的天数，与工时不同（2 人并行 4 小时工时也是 1 天工期）">
                  <InfoCircleOutlined style={{ marginLeft: 4 }} />
                </Tooltip>
              </span>
            }
            extra="留空则按工时与日历每日工时自动折算"
          >
            <InputNumber min={0} max={10000} step={0.5} style={{ width: '100%' }} />
          </Form.Item>
        </div>

        <div style={gridStyle}>
          <Form.Item name="labels" label="标签">
            <Select mode="tags" allowClear placeholder="回车创建标签" />
          </Form.Item>
          <Form.Item
            name="calendar_key"
            label={
              <span>
                工作日历
                <Tooltip title="决定哪些时段算有效工作时间，影响 SLA 计时与排期推演">
                  <InfoCircleOutlined style={{ marginLeft: 4 }} />
                </Tooltip>
              </span>
            }
            extra="留空按任务类型自动匹配"
          >
            <Select
              allowClear
              placeholder="自动匹配"
              options={calendars.map((item) => ({
                value: item.key,
                label: `${item.label}（每日 ${item.hours_per_day}h）`,
              }))}
            />
          </Form.Item>
          <Form.Item name="is_milestone" label="里程碑" valuePropName="checked">
            <Checkbox>标记为零工期的关键节点</Checkbox>
          </Form.Item>
        </div>

        <div style={twoColumnStyle}>
          <Form.Item name="parent_id" label="父任务" extra="子任务进度会按均值自动汇总到父任务">
            <Select allowClear showSearch optionFilterProp="label" placeholder="无父任务" options={parentOptions} />
          </Form.Item>
          <Form.Item name="depends_on" label="前置依赖" extra="所选任务需先完成，本任务才能推进">
            <Select
              allowClear
              mode="multiple"
              showSearch
              optionFilterProp="label"
              placeholder="无前置依赖"
              options={dependencyOptions}
            />
          </Form.Item>
        </div>
      </Form>
    </Modal>
  )
}
