import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, Badge, Button, Card, Descriptions, Divider, Drawer, Empty, Input, List, Space,
  Spin, Tag, Tooltip, Typography, message,
} from 'antd'
import {
  CheckOutlined, CloseOutlined, DeleteOutlined, RobotOutlined, SendOutlined,
  ThunderboltOutlined, WarningOutlined,
} from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { apiErrorMessage } from '@/api/client'
import type { TopologyAiMessage, TopologyDraft } from '@/types/topology'

interface Props {
  open: boolean
  topoId: number
  onClose: () => void
  onApplied: () => void | Promise<void>
}

/** 快捷指令：把常见的「持续改进」意图固化成一键提问 */
const QUICK_ACTIONS: Array<{ label: string; text: string }> = [
  { label: '整体评审', text: '请评审当前拓扑的结构，指出主要问题与改进方向' },
  { label: '检查冗余', text: '请检查当前拓扑是否存在单点故障、缺少冗余或缺少边界防护的地方' },
  { label: '补齐配置', text: '请为当前拓扑中缺少网络配置说明的设备补充建议配置' },
  { label: '优化分层', text: '请检查当前拓扑的层级划分是否合理，并给出调整方案' },
  { label: '补充说明', text: '请为当前拓扑补充拓扑原理、应用场景与设计要点' },
]

/** 整体重绘：直接把描述交给模型产出整图草稿 */
const REDRAW_EXAMPLES: Array<{ label: string; text: string }> = [
  {
    label: '单臂路由',
    text: '重新画一张单臂路由拓扑：路由器通过一条 Trunk 链路下联交换机，路由器上用子接口做各 VLAN 网关，交换机接不同 VLAN 的终端与服务器。',
  },
  {
    label: '总部+分支',
    text: '重新画一张总部与分支互联的拓扑：总部侧有双核心交换机汇聚到防火墙与出口路由器，分支侧有出口路由器，经专线互联。',
  },
  {
    label: '小型办公网',
    text: '重新画一张小型办公网拓扑：一台路由器连接防火墙与接入交换机，接入交换机连接 3 台办公电脑、一台打印机，另有一台无线AP。',
  },
]

/** 补丁操作类型 → 中文标签与颜色 */
const OP_LABELS: Record<string, { label: string; color: string }> = {
  add_node: { label: '新增节点', color: 'green' },
  update_node: { label: '修改节点', color: 'blue' },
  remove_node: { label: '删除节点', color: 'red' },
  add_edge: { label: '新增连线', color: 'green' },
  update_edge: { label: '修改连线', color: 'blue' },
  remove_edge: { label: '删除连线', color: 'red' },
  set_config: { label: '补充配置', color: 'purple' },
}

/** 从补丁操作里取出展示用的节点/连线名称 */
function describeOperation(op: Record<string, unknown>): string {
  const type = String(op.op ?? '')
  const label = OP_LABELS[type]?.label ?? type
  if (type === 'add_edge' || type === 'update_edge' || type === 'remove_edge') {
    return `${label}：${String(op.source ?? '')} → ${String(op.target ?? '')}`
  }
  return `${label}：${String(op.name ?? '')}`
}

export default function TopologyChatDrawer({ open, topoId, onClose, onApplied }: Props) {
  const [messages, setMessages] = useState<TopologyAiMessage[]>([])
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [applying, setApplying] = useState(false)
  const [draft, setDraft] = useState<TopologyDraft | null>(null)
  const [revision, setRevision] = useState<number | undefined>(undefined)
  const bottomRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    let alive = true
    void (async () => {
      try {
        const [topo, sessions] = await Promise.all([
          topologyApi.get(topoId),
          topologyApi.aiSessions(topoId),
        ])
        if (!alive) return
        setRevision(topo.revision)
        const latest = sessions[0]
        if (latest) {
          setSessionId(latest.id)
          const history = await topologyApi.aiMessages(topoId, latest.id)
          if (!alive) return
          setMessages(history)
        } else {
          setSessionId(null)
          setMessages([])
        }
      } catch {
        // 加载历史失败不阻断新会话
      }
    })()
    return () => { alive = false }
  }, [open, topoId])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading])

  const send = async (text?: string) => {
    const content = (text ?? input).trim()
    if (content.length < 2) {
      message.info('请输入你的问题或改进要求')
      return
    }
    setInput('')
    setLoading(true)
    // 先乐观插入用户消息，保证输入即时反馈
    const optimistic: TopologyAiMessage = {
      id: -Date.now(),
      session_id: sessionId ?? 0,
      role: 'user',
      content,
      payload: {},
      base_revision: revision ?? 1,
      created_at: new Date().toISOString(),
    }
    setMessages((prev) => [...prev, optimistic])
    try {
      const res = await topologyApi.aiChat(topoId, {
        message: content,
        session_id: sessionId ?? undefined,
      })
      setSessionId(res.session_id)
      setRevision(res.revision)
      setMessages(res.messages)
      if (res.draft_id) {
        const detail = await topologyApi.drafts(topoId).then(
          (list) => list.find((item) => item.id === res.draft_id) ?? null,
        )
        setDraft(detail)
      }
      if (res.source === 'rule') {
        message.warning(res.fallback_reason ?? '本次未调用大模型，已按本地规则分析')
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
      setMessages((prev) => prev.filter((item) => item.id !== optimistic.id))
    } finally {
      setLoading(false)
    }
  }

  const applyDraft = async () => {
    if (!draft) return
    setApplying(true)
    try {
      // 增量补丁只改动指定对象，可容忍基线漂移；
      // 整体重绘会清空全部内容，必须带 revision 做严格校验。
      const isReplace = draft.mode === 'replace' || draft.replace
      const res = await topologyApi.applyDraft(
        topoId,
        draft.id,
        isReplace ? revision : undefined,
      )
      setRevision(res.revision)
      setDraft(null)
      message.success(res.message)
      await onApplied()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setApplying(false)
    }
  }

  const discardDraft = async () => {
    if (!draft) return
    setApplying(true)
    try {
      await topologyApi.discardDraft(topoId, draft.id)
      setDraft(null)
      message.info('已放弃本次修改建议，拓扑保持不变')
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setApplying(false)
    }
  }

  const newSession = async () => {
    setSessionId(null)
    setMessages([])
    setDraft(null)
    message.info('已开启新会话')
  }

  /** 最后一条助手消息对应的补丁草稿（用于在消息流中直接展示差异） */
  const lastDraftId = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const item = messages[index]
      if (item.role === 'assistant' && item.payload?.draft_id) return item.payload.draft_id
    }
    return null
  }, [messages])

  return (
    <Drawer
      title={
        <Space>
          <RobotOutlined />
          <span>AI 拓扑助手</span>
          {sessionId && <Tag color="blue">会话 #{sessionId}</Tag>}
        </Space>
      }
      width={720}
      open={open}
      onClose={onClose}
      destroyOnClose={false}
      extra={
        <Space>
          <Tooltip title="清空上下文，开始新的会话">
            <Button size="small" icon={<DeleteOutlined />} onClick={() => void newSession()}>
              新会话
            </Button>
          </Tooltip>
        </Space>
      }
    >
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message="持续交互式改进"
          description="助手每轮都会读取当前拓扑的真实状态与体检结果，可给出专业结论并提出细粒度修改建议（如新增汇聚交换机、补充配置说明、调整链路角色）。建议会先显示差异，确认后才写入画布。"
        />

        <div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>快捷提问</Typography.Text>
          <Space wrap style={{ marginTop: 6 }}>
            {QUICK_ACTIONS.map((item) => (
              <Button
                key={item.label}
                size="small"
                icon={<ThunderboltOutlined />}
                disabled={loading}
                onClick={() => void send(item.text)}
              >
                {item.label}
              </Button>
            ))}
          </Space>
        </div>

        <div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>整体重绘</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 11, marginLeft: 6 }}>
            按描述重新绘制整张拓扑（会替换当前内容，应用前可预览差异）
          </Typography.Text>
          <Space wrap style={{ marginTop: 6 }}>
            {REDRAW_EXAMPLES.map((item) => (
              <Button
                key={item.label}
                size="small"
                disabled={loading}
                onClick={() => void send(item.text)}
              >
                {item.label}
              </Button>
            ))}
          </Space>
        </div>

        <div
          style={{
            maxHeight: '46vh', minHeight: 220, overflowY: 'auto',
            background: '#fafafa', border: '1px solid #f0f0f0', borderRadius: 8, padding: 12,
          }}
        >
          {messages.length === 0 && !loading ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="还没有对话。描述你想要的改进，或点击上方快捷提问开始。"
              style={{ marginTop: 60 }}
            />
          ) : (
            <List
              split={false}
              dataSource={messages}
              renderItem={(item) => (
                <List.Item style={{ padding: '8px 0', alignItems: 'flex-start' }}>
                  {item.role === 'user' ? (
                    <div
                      style={{
                        marginLeft: 'auto', maxWidth: '86%', background: '#e6f4ff',
                        borderRadius: 10, padding: '8px 12px', whiteSpace: 'pre-wrap',
                      }}
                    >
                      {item.content}
                    </div>
                  ) : (
                    <div style={{ maxWidth: '100%', width: '100%' }}>
                      <Space size={6} style={{ marginBottom: 4 }}>
                        <Badge status="processing" />
                        <Typography.Text strong style={{ fontSize: 12 }}>AI 助手</Typography.Text>
                        {item.payload?.source === 'ai' ? (
                          <Tag color="green">{item.payload.model ?? '大模型'}</Tag>
                        ) : (
                          <Tag color="orange">本地规则</Tag>
                        )}
                      </Space>
                      <div
                        style={{
                          whiteSpace: 'pre-wrap', lineHeight: 1.85, fontSize: 13,
                          background: '#fff', border: '1px solid #f0f0f0',
                          borderRadius: 10, padding: '8px 12px',
                        }}
                      >
                        {item.content}
                      </div>

                      {item.payload?.warnings && item.payload.warnings.length > 0 && (
                        <Alert
                          type="warning"
                          showIcon
                          style={{ marginTop: 8 }}
                          message="设计体检提示"
                          description={item.payload.warnings.join('；')}
                        />
                      )}
                      {item.payload?.dropped && item.payload.dropped.length > 0 && (
                        <Alert
                          type="warning"
                          showIcon
                          style={{ marginTop: 8 }}
                          message="部分修改建议未采用"
                          description={`以下模型输出不符合补丁格式，已被忽略：${item.payload.dropped.join('；')}`}
                        />
                      )}
                      {item.payload?.errors && item.payload.errors.length > 0 && (
                        <Alert
                          type="error"
                          showIcon
                          style={{ marginTop: 8 }}
                          message="建议无法应用"
                          description={item.payload.errors.join('；')}
                        />
                      )}

                      {item.payload?.mode === 'replace' && item.payload.draft_id && (
                        <Card
                          size="small"
                          style={{ marginTop: 8 }}
                          title="整体重绘建议"
                          extra={
                            item.payload.draft_id === lastDraftId && draft ? (
                              <Space size={4}>
                                <Button
                                  size="small"
                                  type="primary"
                                  icon={<CheckOutlined />}
                                  loading={applying}
                                  disabled={!draft.validation.valid}
                                  onClick={() => void applyDraft()}
                                >
                                  应用
                                </Button>
                                <Button size="small" icon={<CloseOutlined />} onClick={() => void discardDraft()}>
                                  放弃
                                </Button>
                              </Space>
                            ) : null
                          }
                        >
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            已生成整张拓扑草稿，可在下方「待确认」卡片查看完整差异后应用。
                          </Typography.Text>
                        </Card>
                      )}

                      {item.payload?.operations && item.payload.operations.length > 0 && (
                        <Card
                          size="small"
                          style={{ marginTop: 8 }}
                          title="建议的修改"
                          extra={
                            item.payload.draft_id === lastDraftId && draft ? (
                              <Space size={4}>
                                <Button
                                  size="small"
                                  type="primary"
                                  icon={<CheckOutlined />}
                                  loading={applying}
                                  disabled={!draft.validation.valid}
                                  onClick={() => void applyDraft()}
                                >
                                  应用
                                </Button>
                                <Button size="small" icon={<CloseOutlined />} onClick={() => void discardDraft()}>
                                  放弃
                                </Button>
                              </Space>
                            ) : null
                          }
                        >
                          <Space size={4} wrap>
                            {item.payload.operations.map((op, index) => {
                              const type = String(op.op ?? '')
                              const meta = OP_LABELS[type] ?? { label: type, color: 'default' }
                              return (
                                <Tag key={`${type}-${index}`} color={meta.color}>
                                  {describeOperation(op)}
                                </Tag>
                              )
                            })}
                          </Space>
                        </Card>
                      )}
                    </div>
                  )}
                </List.Item>
              )}
            />
          )}
          {loading && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 2px' }}>
              <Spin size="small" />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                正在分析当前拓扑并生成改进建议…
              </Typography.Text>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        {draft && (
          <Card
            size="small"
            title={draft.mode === 'replace' ? '待确认的整体重绘' : '待确认的修改差异'}
            extra={<Tag color="blue">草稿 #{draft.id}</Tag>}
          >
            {draft.mode === 'replace' && draft.base_revision !== revision && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 8 }}
                message={`拓扑已被其他操作修改（当前 r${revision ?? '-'}，草稿基于 r${draft.base_revision}），请重新生成后再应用`}
              />
            )}
            {!draft.validation.valid && (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 8 }}
                message="建议未通过规则校验，无法应用"
                description={draft.validation.errors.join('；')}
              />
            )}
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="修改内容">
                <Space size={4} wrap>
                  {(draft.operation_summaries ?? []).map((text, index) => (
                    <Tag key={`${text}-${index}`}>{text}</Tag>
                  ))}
                  {(draft.operation_summaries ?? []).length === 0 && draft.mode === 'replace' && (
                    <Tag color="blue">
                      将重建 {draft.nodes.length} 个节点、{draft.edges.length} 条连线
                    </Tag>
                  )}
                </Space>
              </Descriptions.Item>
              <Descriptions.Item label="节点变化">
                <Space size={4} wrap>
                  {draft.diff.added_nodes.map((name) => <Tag key={`a-${name}`} color="green">+{name}</Tag>)}
                  {draft.diff.modified_nodes.map((name) => <Tag key={`m-${name}`} color="orange">~{name}</Tag>)}
                  {draft.diff.removed_nodes.map((name) => <Tag key={`r-${name}`} color="red">-{name}</Tag>)}
                  {!draft.diff.added_nodes.length
                    && !draft.diff.modified_nodes.length
                    && !draft.diff.removed_nodes.length
                    && <Typography.Text type="secondary">无节点变化</Typography.Text>}
                </Space>
              </Descriptions.Item>
              <Descriptions.Item label="连线变化">
                <Space size={4}>
                  <Tag color="blue">新增 {draft.diff.added_edges}</Tag>
                  {draft.diff.removed_edges > 0 && <Tag color="red">移除 {draft.diff.removed_edges}</Tag>}
                </Space>
              </Descriptions.Item>
            </Descriptions>
            <Divider style={{ margin: '10px 0' }} />
            <Space wrap>
              <Button
                type="primary"
                icon={<CheckOutlined />}
                loading={applying}
                disabled={
                  !draft.validation.valid
                  || (draft.mode === 'replace' && draft.base_revision !== revision)
                }
                onClick={() => void applyDraft()}
              >
                确认应用
              </Button>
              <Button icon={<CloseOutlined />} loading={applying} onClick={() => void discardDraft()}>
                放弃建议
              </Button>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                <WarningOutlined /> 应用前会自动保存版本快照
              </Typography.Text>
            </Space>
          </Card>
        )}

        <Input.TextArea
          rows={3}
          value={input}
          maxLength={2000}
          showCount
          placeholder="例如：把核心交换机改成双机冗余，并补充每台设备的管理地址规划"
          onChange={(e) => setInput(e.target.value)}
          onPressEnter={(e) => {
            if (!e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }}
        />
        <Button
          type="primary"
          block
          icon={<SendOutlined />}
          loading={loading}
          onClick={() => void send()}
        >
          发送
        </Button>
      </Space>
    </Drawer>
  )
}
