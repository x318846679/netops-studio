import { useState } from 'react'
import { Alert, Button, Card, Drawer, Input, Space, Switch, Tag, Typography, message } from 'antd'
import { RobotOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { apiErrorMessage } from '@/api/client'
import type { TopologyGenerateResult } from '@/types/topology'

interface Props {
  open: boolean
  topoId: number
  onClose: () => void
  onApplied: () => void | Promise<void>
}

const EXAMPLES: Array<{ label: string; text: string }> = [
  {
    label: '三层架构',
    text: '互联网出口连接到出口路由器，路由器接防火墙，防火墙接两台核心交换机；两台核心交换机下挂两台汇聚交换机，汇聚交换机分别连接接入交换机和服务器区，接入交换机连接办公电脑。',
  },
  {
    label: '总部+分支',
    text: '总部有两台核心交换机，分别连接汇聚交换机和防火墙，防火墙连接出口路由器；汇聚交换机下挂接入交换机，接入交换机连接 5 台办公电脑和一台打印机。',
  },
  {
    label: '小型办公网',
    text: '一台路由器连接防火墙和接入交换机，接入交换机连接 3 台办公电脑和一台打印机，另有一台无线AP。',
  },
]

export default function TopologyAiDrawer({ open, topoId, onClose, onApplied }: Props) {
  const [description, setDescription] = useState('')
  const [replace, setReplace] = useState(true)
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<TopologyGenerateResult | null>(null)

  const generate = async () => {
    const text = description.trim()
    if (text.length < 2) {
      message.info('请先描述网络结构，例如「防火墙连接两台核心交换机，核心交换机下挂接入交换机」')
      return
    }
    setLoading(true)
    try {
      const res = await topologyApi.aiGenerate(topoId, {
        description: text,
        apply: true,
        replace,
      })
      setResult(res)
      if (res.applied) {
        message.success(res.summary)
        await onApplied()
      } else {
        message.warning(res.summary)
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Drawer
      title="AI 生成演示拓扑"
      width={460}
      open={open}
      onClose={onClose}
      destroyOnClose={false}
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message="用自然语言描述网络结构，自动绘制演示拓扑"
          description="AI 会按描述生成示意设备与连线并自动分层布局；未启用或未配置大模型时，自动改用内置规则解析（同样能画出标准三层演示拓扑）。生成的设备均为示意设备，不写入设备资产台账。"
        />

        <div>
          <Typography.Text type="secondary">示例描述</Typography.Text>
          <Space wrap style={{ marginTop: 8 }}>
            {EXAMPLES.map((item) => (
              <Button
                key={item.label}
                size="small"
                icon={<ThunderboltOutlined />}
                onClick={() => setDescription(item.text)}
              >
                {item.label}
              </Button>
            ))}
          </Space>
        </div>

        <Input.TextArea
          rows={5}
          value={description}
          maxLength={2000}
          showCount
          placeholder="例如：互联网出口 → 防火墙 → 两台核心交换机 → 汇聚交换机 → 三台接入交换机 → 办公电脑和服务器区"
          onChange={(e) => setDescription(e.target.value)}
        />

        <Space wrap>
          <Typography.Text>覆盖当前画布上的节点与连线</Typography.Text>
          <Switch checked={replace} onChange={setReplace} />
          <Typography.Text type="secondary">
            {replace ? '将清空现有内容后重新绘制' : '在现有拓扑上追加'}
          </Typography.Text>
        </Space>

        <Button
          type="primary"
          block
          icon={<RobotOutlined />}
          loading={loading}
          onClick={() => void generate()}
        >
          生成并绘制拓扑
        </Button>

        {result && (
          <Card
            size="small"
            title="生成结果"
            extra={
              <Tag color={result.source === 'ai' ? 'green' : 'blue'}>
                {result.source === 'ai' ? `AI · ${result.model ?? '大模型'}` : '规则解析'}
              </Tag>
            }
          >
            <div style={{ marginBottom: 8 }}>{result.summary}</div>
            <Space size={8} wrap style={{ marginBottom: 8 }}>
              <Tag color="blue">节点 {result.nodes.length}</Tag>
              <Tag color="cyan">连线 {result.edges.length}</Tag>
              {result.applied && <Tag color="success">已写入 {result.created_nodes} 节点 / {result.created_edges} 连线</Tag>}
            </Space>
            <div style={{ maxHeight: 220, overflowY: 'auto', fontSize: 12, lineHeight: 1.9 }}>
              {result.nodes.map((node) => (
                <span key={node.key} style={{ marginRight: 8 }}>
                  <Tag>{node.name}</Tag>
                </span>
              ))}
            </div>
            {result.intro?.principle && (
              <div style={{ marginTop: 10, paddingTop: 8, borderTop: '1px solid #f0f0f0', fontSize: 12, color: '#595959', lineHeight: 1.7 }}>
                <Typography.Text strong style={{ fontSize: 12 }}>拓扑原理：</Typography.Text>
                {result.intro.principle}
              </div>
            )}
            <div style={{ marginTop: 6, fontSize: 11, color: '#888' }}>
              可通过工具栏「配置清单」查看各设备建议配置，选中设备可在右侧属性面板修改；画布左下角展示拓扑原理、应用场景与设计要点。
            </div>
          </Card>
        )}
      </Space>
    </Drawer>
  )
}
