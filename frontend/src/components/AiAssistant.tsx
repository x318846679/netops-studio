import { useEffect, useState } from 'react'
import {
  Alert, Button, Card, Drawer, Input, InputNumber, Space, Switch, Tag, Typography, message,
} from 'antd'
import { BulbOutlined, RobotOutlined, SendOutlined } from '@ant-design/icons'
import { aiApi } from '@/api/ai'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import type { AiConfig, AiModule, AiOperation, AiSuggestion } from '@/types/ai'

interface Props {
  module: AiModule
  contextId?: number | null
  standalone?: boolean
  buttonText?: string
}

interface ConfigDraft {
  enabled: boolean
  base_url: string
  model: string
  api_key: string
  temperature: number
  max_tokens: number
  timeout_seconds: number
}

const EMPTY_DRAFT: ConfigDraft = {
  enabled: false,
  base_url: 'https://api.openai.com/v1',
  model: 'gpt-4o-mini',
  api_key: '',
  temperature: 0.2,
  max_tokens: 1200,
  timeout_seconds: 60,
}

export default function AiAssistant({ module, contextId, standalone = false, buttonText }: Props) {
  const [open, setOpen] = useState(false)
  const [config, setConfig] = useState<AiConfig | null>(null)
  const [draft, setDraft] = useState<ConfigDraft>(EMPTY_DRAFT)
  const [suggestions, setSuggestions] = useState<AiSuggestion[]>([])
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [operations, setOperations] = useState<AiOperation[]>([])
  const [contextSummary, setContextSummary] = useState('')
  const [allowWrite, setAllowWrite] = useState(true)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const user = useAuthStore((s) => s.user)

  const canConfigure = !!user && (
    user.is_superuser
    || user.permissions.includes('*')
    || user.permissions.includes('ai:*')
    || user.permissions.includes('ai:write')
  )
  const canAiWrite = canConfigure
  const effectiveAllowWrite = allowWrite && canAiWrite

  const loadConfig = async () => {
    try {
      const next = await aiApi.config()
      setConfig(next)
      setDraft({
        enabled: next.enabled,
        base_url: next.base_url,
        model: next.model,
        api_key: '',
        temperature: next.temperature,
        max_tokens: next.max_tokens,
        timeout_seconds: next.timeout_seconds,
      })
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  useEffect(() => {
    aiApi.suggestions(module).then(setSuggestions).catch(() => setSuggestions([]))
  }, [module])

  useEffect(() => {
    if (standalone) void loadConfig()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [standalone])

  const send = async (preset?: string) => {
    const text = (preset ?? question).trim()
    if (!text) {
      message.info('请输入要询问的问题')
      return
    }
    setLoading(true)
    try {
      const result = await aiApi.chat({
        question: text,
        module,
        context_id: contextId ?? undefined,
        allow_write: effectiveAllowWrite,
      })
      setAnswer(result.answer)
      setOperations(result.operations ?? [])
      setContextSummary(result.context_summary)
      setQuestion(preset ?? '')
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  const saveConfig = async () => {
    setSaving(true)
    try {
      const payload: Record<string, unknown> = {
        enabled: draft.enabled,
        base_url: draft.base_url,
        model: draft.model,
        temperature: draft.temperature,
        max_tokens: draft.max_tokens,
        timeout_seconds: draft.timeout_seconds,
      }
      if (draft.api_key.trim()) payload.api_key = draft.api_key.trim()
      const next = await aiApi.saveConfig(payload)
      setConfig(next)
      setDraft((prev) => ({ ...prev, api_key: '' }))
      message.success('AI 配置已保存，API Key 已加密存储')
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const chatBody = (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <Alert
        type={config?.enabled ? 'success' : 'warning'}
        showIcon
        message={config
          ? `当前模型：${config.model} · ${config.has_api_key ? 'API Key 已配置' : '尚未配置 API Key'}`
          : '正在读取 AI 配置…'}
        description={contextSummary || '提问后将展示本次注入的上下文摘要。'}
      />
      <Space wrap>
        <Typography.Text>允许 AI 直接修改平台数据</Typography.Text>
        <Switch
          checked={effectiveAllowWrite}
          disabled={!canAiWrite}
          onChange={setAllowWrite}
        />
        <Typography.Text type="secondary">
          {canAiWrite
            ? '开启后 AI 可执行白名单数据的增删改；远程设备操作始终禁止。'
            : '当前账号缺少 ai:write 权限，仅可使用只读问答。'}
        </Typography.Text>
      </Space>
      <div>
        <Typography.Text type="secondary">推荐问题</Typography.Text>
        <Space wrap style={{ marginTop: 8 }}>
          {suggestions.map((item) => (
            <Button key={item.label} size="small" icon={<BulbOutlined />} onClick={() => send(item.question)}>
              {item.label}
            </Button>
          ))}
        </Space>
      </div>
      <Input.TextArea
        rows={standalone ? 5 : 4}
        value={question}
        placeholder={
          module === 'inventory'
            ? '可直接粘贴多行物资清单：名称 / 规格 / 数量（每行一条）'
            : '例如：登记一台设备并把状态改为 online；或查询当前所有站点'
        }
        onChange={(e) => setQuestion(e.target.value)}
        onPressEnter={(e) => {
          if (!e.shiftKey && !e.ctrlKey && !e.metaKey) {
            e.preventDefault()
            void send()
          }
        }}
      />
      <Button type="primary" icon={<SendOutlined />} loading={loading} onClick={() => send()}>
        发送
      </Button>
      {answer && (
        <Card key="answer" size="small" title="AI 回答">
          <pre style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 1.7 }}>
            {answer}
          </pre>
        </Card>
      )}
      {operations.length > 0 && (
        <Card key="operations" size="small" title={`本次 AI 操作（${operations.length}）`}>
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {operations.map((op, index) => (
              <div key={`${op.tool}-${index}`} style={{ lineHeight: 1.6 }}>
                <Space wrap size={6}>
                  <Tag color={op.status === 'success' ? 'green' : 'red'}>
                    {op.status === 'success' ? '成功' : '失败'}
                  </Tag>
                  <Typography.Text code>{op.resource}</Typography.Text>
                  <Typography.Text type="secondary">{op.action}</Typography.Text>
                </Space>
                <div>{op.summary}</div>
                {op.error && <Typography.Text type="danger">{op.error}</Typography.Text>}
              </div>
            ))}
          </Space>
        </Card>
      )}
    </Space>
  )

  if (standalone) {
    return (
      <div>
        <Card
          title="模型配置"
          extra={<Tag color={config?.has_api_key ? 'success' : 'warning'}>{config?.has_api_key ? '密钥已配置' : '未配置密钥'}</Tag>}
        >
          {canConfigure ? (
            <Space direction="vertical" style={{ width: '100%' }} size={12}>
              <Space wrap>
                <Typography.Text style={{ width: 88 }}>启用助手</Typography.Text>
                <Switch checked={draft.enabled} onChange={(value) => setDraft((prev) => ({ ...prev, enabled: value }))} />
              </Space>
              <Space wrap>
                <Typography.Text style={{ width: 88 }}>接口地址</Typography.Text>
                <Input
                  style={{ width: 420 }}
                  value={draft.base_url}
                  placeholder="https://api.openai.com/v1"
                  onChange={(e) => setDraft((prev) => ({ ...prev, base_url: e.target.value }))}
                />
              </Space>
              <Space wrap>
                <Typography.Text style={{ width: 88 }}>模型名称</Typography.Text>
                <Input
                  style={{ width: 420 }}
                  value={draft.model}
                  placeholder="gpt-4o-mini"
                  onChange={(e) => setDraft((prev) => ({ ...prev, model: e.target.value }))}
                />
              </Space>
              <Space wrap>
                <Typography.Text style={{ width: 88 }}>API Key</Typography.Text>
                <Input.Password
                  style={{ width: 420 }}
                  value={draft.api_key}
                  placeholder={config?.has_api_key ? '已配置，留空表示不修改' : '请输入 API Key'}
                  onChange={(e) => setDraft((prev) => ({ ...prev, api_key: e.target.value }))}
                />
              </Space>
              <Space wrap>
                <Typography.Text style={{ width: 88 }}>温度 / 最大 Token</Typography.Text>
                <InputNumber min={0} max={2} step={0.1} value={draft.temperature}
                  onChange={(value) => setDraft((prev) => ({ ...prev, temperature: value ?? 0.2 }))} />
                <InputNumber min={1} max={8192} value={draft.max_tokens}
                  onChange={(value) => setDraft((prev) => ({ ...prev, max_tokens: value ?? 1200 }))} />
                <InputNumber min={5} max={300} value={draft.timeout_seconds} addonAfter="秒"
                  onChange={(value) => setDraft((prev) => ({ ...prev, timeout_seconds: value ?? 60 }))} />
              </Space>
              <Button type="primary" loading={saving} onClick={saveConfig}>保存配置</Button>
              <Typography.Text type="secondary">
                支持 OpenAI 兼容的 /chat/completions 接口。API Key 使用平台凭据库加密保存，不会返回给前端。
              </Typography.Text>
            </Space>
          ) : (
            <Alert type="info" showIcon message="当前账号可查看 AI 配置，但没有修改权限。" />
          )}
        </Card>
        <Card title="智能问答" style={{ marginTop: 16 }}>{chatBody}</Card>
      </div>
    )
  }

  return (
    <>
      <Button icon={<RobotOutlined />} onClick={() => { setOpen(true); if (!config) void loadConfig() }}>
        {buttonText ?? 'AI 助手'}
      </Button>
      <Drawer
        title={`AI 助手 · ${module}`}
        width={520}
        open={open}
        onClose={() => setOpen(false)}
        destroyOnClose={false}
      >
        {chatBody}
      </Drawer>
    </>
  )
}
