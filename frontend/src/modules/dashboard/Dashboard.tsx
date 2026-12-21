import { useEffect, useState } from 'react'
import { Card, Col, List, Progress, Row, Statistic, Tag, Typography, message } from 'antd'
import {
  CloudServerOutlined, DatabaseOutlined, DisconnectOutlined, HddOutlined,
  LinkOutlined, WifiOutlined,
} from '@ant-design/icons'
import { api, apiErrorMessage } from '@/api/client'

interface Summary {
  devices_total: number
  devices_online: number
  devices_offline: number
  links_total: number
  links_fault: number
  prefixes_total: number
  ip_total: number
  ip_usage_percent: number
  racks_total: number
  rack_usage_percent: number
  recent_activities: Array<{
    id: number
    username: string | null
    action: string
    result: string
    created_at: string
  }>
}

export default function Dashboard() {
  const [data, setData] = useState<Summary | null>(null)

  useEffect(() => {
    api.get<Summary>('/dashboard/summary')
      .then((res) => setData(res.data))
      .catch((error) => message.error(apiErrorMessage(error)))
  }, [])

  if (!data) return <Card loading />

  return (
    <div>
      <Typography.Title level={4}>首页仪表盘</Typography.Title>
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} lg={6}>
          <Card className="stat-card">
            <Statistic title="设备总数" value={data.devices_total} prefix={<CloudServerOutlined />} />
            <div style={{ marginTop: 8 }}>
              <Tag color="success"><WifiOutlined /> 在线 {data.devices_online}</Tag>
              <Tag color="default"><DisconnectOutlined /> 离线 {data.devices_offline}</Tag>
            </div>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card className="stat-card">
            <Statistic title="链路数量" value={data.links_total} prefix={<LinkOutlined />} />
            <div style={{ marginTop: 8 }}><Tag color={data.links_fault ? 'error' : 'success'}>故障 {data.links_fault}</Tag></div>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card className="stat-card">
            <Statistic title="网段数量" value={data.prefixes_total} prefix={<DatabaseOutlined />} />
            <div style={{ marginTop: 8 }}>
              <Progress percent={data.ip_usage_percent} size="small" format={(p) => `IP 使用率 ${p}%`} />
            </div>
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card className="stat-card">
            <Statistic title="机柜数量" value={data.racks_total} prefix={<HddOutlined />} />
            <div style={{ marginTop: 8 }}>
              <Progress percent={data.rack_usage_percent} size="small" format={(p) => `机柜使用率 ${p}%`} />
            </div>
          </Card>
        </Col>
      </Row>
      <Card title="最近操作记录" style={{ marginTop: 8 }}>
        <List
          dataSource={data.recent_activities}
          locale={{ emptyText: '暂无操作记录' }}
          renderItem={(item) => (
            <List.Item>
              <List.Item.Meta
                title={<span>{item.action} <Tag color={item.result === 'success' ? 'success' : 'error'}>{item.result}</Tag></span>}
                description={`${item.username ?? '系统'} · ${item.created_at}`}
              />
            </List.Item>
          )}
        />
      </Card>
    </div>
  )
}
