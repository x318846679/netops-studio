import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Drawer, Empty, List, Space,
  Statistic, Table, Tag, Tooltip, Typography, message,
} from 'antd'
import {
  CheckCircleOutlined, RobotOutlined, ThunderboltOutlined, WarningOutlined,
} from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { apiErrorMessage } from '@/api/client'
import type {
  AnalysisDeviceOption, AnalysisLink, AnalysisPrefix, TopologyAnalysis,
} from '@/types/topology'
import { CONFIDENCE_META, PREFIX_SOURCE_LABELS } from '@/types/topology'

interface Props {
  open: boolean
  topoId: number
  onClose: () => void
  onApplied: () => void | Promise<void>
}

/** 连线在草稿中的唯一标识：源设备+接口 -> 目标设备+接口 */
function linkKey(link: AnalysisLink): string {
  return `${link.source_device_id}:${link.source_interface || '-'}->` +
    `${link.target_device_id || '-'}:${link.target_interface || '-'}`
}

export default function TopologyAnalysisDrawer({ open, topoId, onClose, onApplied }: Props) {
  const [loading, setLoading] = useState(false)
  const [applying, setApplying] = useState(false)
  const [devicesLoading, setDevicesLoading] = useState(false)
  const [deviceOptions, setDeviceOptions] = useState<AnalysisDeviceOption[]>([])
  const [selectedDeviceIds, setSelectedDeviceIds] = useState<number[]>([])
  const [analysis, setAnalysis] = useState<TopologyAnalysis | null>(null)
  const [selectedLinks, setSelectedLinks] = useState<string[]>([])
  const [selectedPrefixes, setSelectedPrefixes] = useState<string[]>([])
  const [createNodes, setCreateNodes] = useState(true)
  const [aiOpen, setAiOpen] = useState(false)

  const runAnalysis = useCallback(async (deviceIds: number[] = selectedDeviceIds) => {
    setLoading(true)
    try {
      const result = await topologyApi.analyze(topoId, deviceIds)
      setAnalysis(result)
      // 默认勾选高置信度、且尚未存在的条目
      setSelectedLinks(
        result.links
          .filter((l) => l.confidence === 'high' && !l.already_exists)
          .map(linkKey),
      )
      setSelectedPrefixes(
        result.prefixes
          .filter((p) => p.confidence === 'high' && !p.already_exists)
          .map((p) => p.cidr),
      )
      if (result.summary.link_count === 0 && result.summary.prefix_count === 0) {
        message.warning('未从选中设备的采集配置中分析出线路关系或网段，请确认已执行「拓扑发现采集」')
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [topoId, selectedDeviceIds])

  // 打开时加载可分析设备并默认全选，然后执行首次分析
  useEffect(() => {
    if (!open) return
    let cancelled = false
    setAnalysis(null)
    setAiOpen(false)
    setDevicesLoading(true)
    topologyApi.analysisDevices(topoId)
      .then((options) => {
        if (cancelled) return
        setDeviceOptions(options)
        const allIds = options.map((o) => o.device_id)
        setSelectedDeviceIds(allIds)
        return runAnalysis(allIds)
      })
      .catch((e) => {
        if (!cancelled) message.error(apiErrorMessage(e))
      })
      .finally(() => { if (!cancelled) setDevicesLoading(false) })
    return () => { cancelled = true }
    // 首次打开时加载一次；runAnalysis 依赖 selectedDeviceIds，不放入依赖避免循环
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, topoId])

  const apply = async () => {
    if (!analysis) return
    if (selectedLinks.length === 0 && selectedPrefixes.length === 0) {
      message.warning('请至少勾选一项要写入的内容')
      return
    }
    setApplying(true)
    try {
      const result = await topologyApi.applyAnalysis(topoId, {
        link_keys: selectedLinks,
        prefix_cidrs: selectedPrefixes,
        create_missing_nodes: createNodes,
        device_ids: analysis.device_ids,
      })
      message.success(`已应用：${result.message}`)
      if (result.skipped.length > 0) {
        message.info(`跳过 ${result.skipped.length} 项：${result.skipped[0]}`)
      }
      await onApplied()
      onClose()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setApplying(false)
    }
  }

  const linkRows = useMemo(() => analysis?.links ?? [], [analysis])
  const prefixRows = useMemo(() => analysis?.prefixes ?? [], [analysis])

  const summary = analysis?.summary

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={900}
      title="拓扑自动分析"
      destroyOnHidden
      extra={
        <Space>
          <Button icon={<ThunderboltOutlined />} onClick={() => runAnalysis()} loading={loading}>
            重新分析
          </Button>
          <Button
            type="primary"
            onClick={apply}
            loading={applying}
            disabled={!analysis || (selectedLinks.length === 0 && selectedPrefixes.length === 0)}
          >
            应用到拓扑（{selectedLinks.length} 连线 / {selectedPrefixes.length} 网段）
          </Button>
        </Space>
      }
    >
      {loading && !analysis ? (
        <div style={{ textAlign: 'center', padding: 40 }}>
          <Typography.Text type="secondary">正在解析采集配置…</Typography.Text>
        </div>
      ) : !analysis ? (
        <Empty description="暂无分析结果" />
      ) : (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Card
            size="small"
            title={`分析范围（已选 ${selectedDeviceIds.length} / ${deviceOptions.length} 台设备）`}
            extra={
              <Space size={4}>
                <Button
                  size="small"
                  type="link"
                  onClick={() => setSelectedDeviceIds(deviceOptions.map((o) => o.device_id))}
                >
                  全选
                </Button>
                <Button size="small" type="link" onClick={() => setSelectedDeviceIds([])}>清空</Button>
              </Space>
            }
          >
            {devicesLoading ? (
              <Typography.Text type="secondary">正在加载可分析设备…</Typography.Text>
            ) : deviceOptions.length === 0 ? (
              <Empty description="暂无已采集配置的设备，请先执行配置采集或拓扑发现采集" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <Checkbox.Group
                value={selectedDeviceIds}
                onChange={(vals) => setSelectedDeviceIds(vals as number[])}
                style={{ width: '100%' }}
              >
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {deviceOptions.map((opt) => (
                    <Checkbox key={opt.device_id} value={opt.device_id}>
                      <Space size={4}>
                        <span>{opt.device_name}</span>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {opt.management_ip ?? '无地址'}
                        </Typography.Text>
                        {opt.has_backup && <Tag color="blue" style={{ margin: 0 }}>配置 v{opt.backup_version}</Tag>}
                        {opt.has_discovery && <Tag color="green" style={{ margin: 0 }}>发现</Tag>}
                      </Space>
                    </Checkbox>
                  ))}
                </div>
              </Checkbox.Group>
            )}
            <div style={{ marginTop: 8 }}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                仅分析所选设备之间的线路与网段关系；勾选后点「重新分析」生效。
              </Typography.Text>
            </div>
          </Card>

          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            <Statistic title="分析设备" value={summary?.device_count ?? 0} valueStyle={{ fontSize: 20 }} />
            <Statistic title="推断线路" value={summary?.link_count ?? 0} valueStyle={{ fontSize: 20 }} />
            <Statistic
              title="高置信度线路"
              value={summary?.high_confidence_links ?? 0}
              valueStyle={{ fontSize: 20, color: '#52c41a' }}
            />
            <Statistic title="推断网段" value={summary?.prefix_count ?? 0} valueStyle={{ fontSize: 20 }} />
            <Statistic
              title="新增网段"
              value={summary?.new_prefix_count ?? 0}
              valueStyle={{ fontSize: 20, color: '#1668dc' }}
            />
          </div>

          <Alert
            type="info"
            showIcon
            message="分析结果为草稿，不会自动写入。每一项都标注了推断依据，请核对后勾选采纳；采纳后会自动按上下游关系重新布局并保存。"
          />

          {analysis.ai_comment && (
            <Card
              size="small"
              title={<span><RobotOutlined /> AI 辅助解读</span>}
              extra={<Button size="small" type="link" onClick={() => setAiOpen(!aiOpen)}>
                {aiOpen ? '收起' : '展开'}
              </Button>}
            >
              <div style={{ fontSize: 13, whiteSpace: 'pre-wrap', lineHeight: 1.9 }}>
                {aiOpen ? analysis.ai_comment : `${analysis.ai_comment.slice(0, 120)}…`}
              </div>
            </Card>
          )}

          <Card size="small" title={`推断出的线路关系（${linkRows.length}）`}>
            {linkRows.length === 0 ? (
              <Empty
                description="未推断出跨设备线路。线路关系需要多台设备都有采集配置或 LLDP 邻居数据。"
                image={Empty.PRESENTED_IMAGE_SIMPLE}
              />
            ) : (
              <Table
                size="small"
                rowKey={linkKey}
                pagination={false}
                dataSource={linkRows}
                scroll={{ y: 260 }}
                rowSelection={{
                  selectedRowKeys: selectedLinks,
                  onChange: (keys) => setSelectedLinks(keys as string[]),
                  getCheckboxProps: (row) => ({
                    disabled: row.already_exists,
                  }),
                }}
                columns={[
                  {
                    title: '源设备',
                    dataIndex: 'source_device_name',
                    width: 130,
                    render: (v: string, row: AnalysisLink) => (
                      <div style={{ fontSize: 12 }}>
                        <div>{v}</div>
                        <div style={{ color: '#8c8c8c' }}>{row.source_interface ?? '未指定接口'}</div>
                      </div>
                    ),
                  },
                  {
                    title: '目标设备',
                    dataIndex: 'target_device_name',
                    width: 130,
                    render: (v: string | null, row: AnalysisLink) => (
                      <div style={{ fontSize: 12 }}>
                        <div>{v ?? '未知'}</div>
                        <div style={{ color: '#8c8c8c' }}>{row.target_interface ?? '未指定接口'}</div>
                      </div>
                    ),
                  },
                  {
                    title: '置信度',
                    dataIndex: 'confidence',
                    width: 96,
                    render: (v: AnalysisLink['confidence']) => (
                      <Tag color={CONFIDENCE_META[v]?.color}>{CONFIDENCE_META[v]?.label ?? v}</Tag>
                    ),
                  },
                  {
                    title: '推断依据',
                    dataIndex: 'evidence',
                    render: (v: string) => (
                      <Tooltip title={v}>
                        <span style={{ fontSize: 12, color: '#595959' }}>{v}</span>
                      </Tooltip>
                    ),
                  },
                  {
                    title: '状态',
                    dataIndex: 'already_exists',
                    width: 90,
                    render: (v: boolean) => (
                      v ? <Tag>已存在</Tag> : <Tag color="green">新增</Tag>
                    ),
                  },
                ]}
              />
            )}
          </Card>

          <Card size="small" title={`推断出的 IP 网段（${prefixRows.length}）`}>
            {prefixRows.length === 0 ? (
              <Empty description="未推断出网段" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <Table
                size="small"
                rowKey="cidr"
                pagination={false}
                dataSource={prefixRows}
                scroll={{ y: 260 }}
                rowSelection={{
                  selectedRowKeys: selectedPrefixes,
                  onChange: (keys) => setSelectedPrefixes(keys as string[]),
                  getCheckboxProps: (row) => ({
                    disabled: row.already_exists,
                  }),
                }}
                columns={[
                  { title: '网段', dataIndex: 'cidr', width: 150 },
                  {
                    title: '来源',
                    dataIndex: 'source',
                    width: 100,
                    render: (v: string) => <Tag>{PREFIX_SOURCE_LABELS[v] ?? v}</Tag>,
                  },
                  {
                    title: '网关',
                    dataIndex: 'gateway',
                    width: 120,
                    render: (v: string | null) => v ?? '-',
                  },
                  {
                    title: '置信度',
                    dataIndex: 'confidence',
                    width: 96,
                    render: (v: AnalysisPrefix['confidence']) => (
                      <Tag color={CONFIDENCE_META[v]?.color}>{CONFIDENCE_META[v]?.label ?? v}</Tag>
                    ),
                  },
                  {
                    title: '推断依据',
                    dataIndex: 'evidence',
                    render: (v: string) => (
                      <Tooltip title={v}>
                        <span style={{ fontSize: 12, color: '#595959' }}>{v}</span>
                      </Tooltip>
                    ),
                  },
                  {
                    title: '状态',
                    dataIndex: 'already_exists',
                    width: 90,
                    render: (v: boolean) => (
                      v ? <Tag>已存在</Tag> : <Tag color="green">新增</Tag>
                    ),
                  },
                ]}
              />
            )}
          </Card>

          {analysis.analyzed_devices.length > 0 && (
            <Card size="small" title="参与分析的设备">
              <List
                size="small"
                dataSource={analysis.analyzed_devices}
                renderItem={(d) => (
                  <List.Item>
                    <List.Item.Meta
                      title={
                        <span style={{ fontSize: 13 }}>
                          {d.device_name}
                          <span style={{ color: '#8c8c8c', fontWeight: 400, marginLeft: 8 }}>
                            {d.management_ip ?? '-'}
                            {d.backup_version ? ` · 配置 v${d.backup_version}` : ' · 无配置备份'}
                          </span>
                        </span>
                      }
                      description={
                        <span style={{ fontSize: 12 }}>
                          {d.ip_interface_count} 个带 IP 接口 · {d.static_route_count} 条静态路由 ·
                          {' '}{d.address_set_count} 个地址集合
                          {Object.keys(d.address_sets).length > 0 && (
                            <>
                              {' '}· 地址集合：
                              {Object.entries(d.address_sets).map(([name, cidrs]) => (
                                <Tooltip key={name} title={cidrs.join('、')}>
                                  <Tag style={{ marginLeft: 4 }}>{name}</Tag>
                                </Tooltip>
                              ))}
                            </>
                          )}
                        </span>
                      }
                    />
                  </List.Item>
                )}
              />
            </Card>
          )}

          <Card size="small">
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Checkbox
                checked={createNodes}
                onChange={(e) => setCreateNodes(e.target.checked)}
              >
                自动把分析到的设备补充为拓扑节点（未加入该拓扑的设备）
              </Checkbox>
              <Alert
                type="warning"
                showIcon
                icon={<WarningOutlined />}
                message="应用后会创建链路、连线与网段记录。低置信度条目建议先人工核对设备实际连线后再采纳。"
              />
              <div style={{ fontSize: 12, color: '#8c8c8c' }}>
                <CheckCircleOutlined /> 已选择 {selectedLinks.length} 条连线、
                {selectedPrefixes.length} 个网段
              </div>
            </Space>
          </Card>
        </Space>
      )}
    </Drawer>
  )
}
