import { useMemo } from 'react'
import { Alert, Button, Card, Drawer, Empty, Space, Tag, Typography } from 'antd'
import { AimOutlined } from '@ant-design/icons'
import type { TopoEdge, TopoNode } from '@/types/topology'
import { runDesignCheck, type CheckSeverity } from './topologyDesign'

interface Props {
  open: boolean
  onClose: () => void
  nodes: TopoNode[]
  edges: TopoEdge[]
  onLocate: (nodeId: number) => void
}

const SEVERITY_META: Record<CheckSeverity, { label: string; color: string }> = {
  error: { label: '严重', color: 'error' },
  warn: { label: '风险', color: 'warning' },
  info: { label: '建议', color: 'processing' },
}

export default function TopologyCheckDrawer({ open, onClose, nodes, edges, onLocate }: Props) {
  const result = useMemo(() => runDesignCheck(nodes, edges), [nodes, edges])
  const deviceCount = nodes.filter((n) => !n.is_group).length
  const nameById = useMemo(() => new Map(nodes.map((n) => [n.id, n.name])), [nodes])

  return (
    <Drawer
      title="拓扑设计体检"
      width={480}
      open={open}
      onClose={onClose}
      destroyOnClose={false}
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message="按分层架构与高可用规范检查当前拓扑"
          description="检查单点故障、绕过防火墙、IP 冲突、并行链路、配置与带宽标注等常见设计问题；结果仅基于当前画布，不修改任何数据。"
        />

        <Space size={8} wrap>
          <Tag color="blue">设备 {deviceCount}</Tag>
          <Tag color="cyan">连线 {edges.length}</Tag>
          <Tag color="error">严重 {result.counts.error}</Tag>
          <Tag color="warning">风险 {result.counts.warn}</Tag>
          <Tag color="processing">建议 {result.counts.info}</Tag>
        </Space>

        {result.issues.length === 0 ? (
          <Empty description="未发现明显设计风险，拓扑结构符合分层与冗余规范" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            {result.issues.map((issue) => {
              const meta = SEVERITY_META[issue.severity]
              const locateIds = issue.nodeIds.slice(0, 5)
              return (
                <Card key={issue.key} size="small" styles={{ body: { padding: '10px 12px' } }}>
                  <Space direction="vertical" size={6} style={{ width: '100%' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <Tag color={meta.color} style={{ marginInlineEnd: 0 }}>{meta.label}</Tag>
                      <Typography.Text strong>{issue.title}</Typography.Text>
                    </div>
                    <div style={{ fontSize: 12, color: '#595959', lineHeight: 1.7 }}>{issue.detail}</div>
                    {locateIds.length > 0 && (
                      <Space size={4} wrap>
                        {locateIds.map((id) => (
                          <Button
                            key={id}
                            size="small"
                            type="link"
                            icon={<AimOutlined />}
                            style={{ padding: 0, height: 'auto', fontSize: 12 }}
                            onClick={() => onLocate(id)}
                          >
                            定位 {nameById.get(id) ?? `节点 #${id}`}
                          </Button>
                        ))}
                        {issue.nodeIds.length > locateIds.length && (
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            等 {issue.nodeIds.length} 个节点
                          </Typography.Text>
                        )}
                      </Space>
                    )}
                  </Space>
                </Card>
              )
            })}
          </Space>
        )}
      </Space>
    </Drawer>
  )
}
