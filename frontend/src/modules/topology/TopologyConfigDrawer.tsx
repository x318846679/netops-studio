import { useEffect, useMemo, useState } from 'react'
import {
  Button, Drawer, Empty, Input, Space, Tag, Typography, message,
} from 'antd'
import {
  AimOutlined, CopyOutlined, FileTextOutlined, SearchOutlined,
} from '@ant-design/icons'
import type { TopoNode } from '@/types/topology'
import {
  CONFIG_CATEGORIES, configToMarkdown, deviceTypeLabel, groupConfigsByLayer,
  groupItemsByCategory, layerGroupName, type ConfigItem,
} from './topologyConfig'

interface Props {
  open: boolean
  nodes: TopoNode[]
  onClose: () => void
  onLocate: (nodeId: number) => void
}

const LAYER_COLORS = ['#722ed1', '#1677ff', '#fa541c', '#13c2c2', '#2f54eb', '#52c41a', '#faad14', '#8c8c8c']

const TOKEN_RE = /(\b\d{1,3}(?:\.\d{1,3}){3}(?:\/\d+)?\b|\b(?:VLAN|VLANIF|GE|XGE|Eth-Trunk|Trunk|OSPF|BGP|ACL|NAT|DHCP|VRRP|STP|QoS|Loopback|dot1q|802\.1Q|WPA2?|802\.1X|PoE|DNS|SNMP|NTP|DMZ|IPSec|CAPWAP|SSID)\b[0-9A-Za-z_./-]*|\b[A-Z]{2,}\d+(?:\/\d+)*(?:\.\d+)?\b)/g

function RichConfigText({ text }: { text: string }) {
  const parts = text.split(TOKEN_RE)
  return (
    <>
      {parts.map((part, index) => (
        index % 2 === 1 ? (
          <code
            key={index}
            style={{
              fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
              fontSize: 12,
              color: '#1d39c4',
              background: '#f0f5ff',
              border: '1px solid #d6e4ff',
              borderRadius: 4,
              padding: '0 5px',
              margin: '0 1px',
              lineHeight: '20px',
              display: 'inline-block',
              whiteSpace: 'nowrap',
            }}
          >
            {part}
          </code>
        ) : (
          <span key={index}>{part}</span>
        )
      ))}
    </>
  )
}

async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success(`${label}已复制`)
  } catch {
    message.warning('浏览器未授权剪贴板，请手动选择复制')
  }
}

export default function TopologyConfigDrawer({ open, nodes, onClose, onLocate }: Props) {
  const [keyword, setKeyword] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const groups = useMemo(() => groupConfigsByLayer(nodes), [nodes])
  const allEntries = useMemo(() => groups.flatMap((g) => g.entries), [groups])

  const filteredGroups = useMemo(() => {
    const kw = keyword.trim().toLowerCase()
    if (!kw) return groups
    return groups
      .map((g) => ({
        ...g,
        entries: g.entries.filter((entry) =>
          `${entry.node.name} ${entry.node.device_ip ?? ''} ${entry.node.zone ?? ''} ${entry.node.config_note ?? ''}`
            .toLowerCase().includes(kw),
        ),
      }))
      .filter((g) => g.entries.length > 0)
  }, [groups, keyword])

  const filteredEntries = useMemo(() => filteredGroups.flatMap((g) => g.entries), [filteredGroups])

  useEffect(() => {
    if (!open) return
    if (!filteredEntries.some((e) => e.node.id === selectedId)) {
      setSelectedId(filteredEntries[0]?.node.id ?? null)
    }
  }, [open, filteredEntries, selectedId])

  const selected = filteredEntries.find((e) => e.node.id === selectedId) ?? null
  const selectedSections = useMemo(
    () => (selected ? groupItemsByCategory(selected.items) : []),
    [selected],
  )
  const totalItems = allEntries.reduce((sum, e) => sum + e.items.length, 0)
  const layerColor = selected ? LAYER_COLORS[selected.layer % LAYER_COLORS.length] : '#1677ff'

  const copyDevice = () => {
    if (!selected) return
    const text = [
      `### ${selected.node.name}${selected.node.device_ip ? `（${selected.node.device_ip}）` : ''}`,
      ...selected.items.map((item, index) => `${index + 1}. ${item.text}`),
    ].join('\n')
    void copyText(text, `「${selected.node.name}」配置`)
  }

  return (
    <Drawer
      title={
        <Space size={8}>
          <FileTextOutlined style={{ color: '#1677ff' }} />
          <span>设备建议配置手册</span>
        </Space>
      }
      extra={
        <Button
          size="small"
          icon={<CopyOutlined />}
          disabled={!allEntries.length}
          onClick={() => void copyText(configToMarkdown(nodes), '完整配置手册（Markdown）')}
        >
          复制全部（Markdown）
        </Button>
      }
      width={980}
      open={open}
      onClose={onClose}
      destroyOnClose={false}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12, flexWrap: 'wrap' }}>
        <Input
          allowClear
          style={{ flex: 1, minWidth: 260 }}
          prefix={<SearchOutlined style={{ color: '#bfbfbf' }} />}
          placeholder="搜索设备名称、IP、区域或配置内容"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <Space size={6}>
          <Tag color="blue" style={{ marginInlineEnd: 0 }}>{allEntries.length} 台设备</Tag>
          <Tag style={{ marginInlineEnd: 0 }}>{totalItems} 条配置</Tag>
        </Space>
      </div>

      {!filteredEntries.length ? (
        <Empty
          style={{ marginTop: 64 }}
          description={keyword ? '没有匹配的设备或配置项' : '当前拓扑暂无设备建议配置'}
          image={Empty.PRESENTED_IMAGE_SIMPLE}
        />
      ) : (
        <div style={{ display: 'flex', gap: 14, alignItems: 'stretch', height: 'calc(100vh - 200px)' }}>
          {/* 左侧：按网络层级分组的设备目录 */}
          <div
            style={{
              width: 268, flexShrink: 0, overflowY: 'auto',
              border: '1px solid #f0f0f0', borderRadius: 10,
              background: '#fff', padding: '10px 8px',
            }}
          >
            {filteredGroups.map((group) => {
              const color = LAYER_COLORS[group.layer % LAYER_COLORS.length]
              return (
                <div key={group.layer} style={{ marginBottom: 10 }}>
                  <div
                    style={{
                      display: 'flex', alignItems: 'center', gap: 7,
                      fontSize: 12, fontWeight: 600, color: '#595959',
                      padding: '6px 8px 4px',
                    }}
                  >
                    <span style={{ width: 3, height: 13, borderRadius: 2, background: color }} />
                    <span style={{ flex: 1 }}>{layerGroupName(group.layer)}</span>
                    <span style={{ color: '#bfbfbf', fontWeight: 400 }}>{group.entries.length}</span>
                  </div>
                  {group.entries.map((entry) => {
                    const active = entry.node.id === selectedId
                    return (
                      <button
                        key={entry.node.id}
                        type="button"
                        onClick={() => setSelectedId(entry.node.id)}
                        style={{
                          display: 'block', width: '100%', textAlign: 'left', cursor: 'pointer',
                          border: '1px solid ' + (active ? '#91caff' : 'transparent'),
                          background: active ? '#e6f4ff' : 'transparent',
                          borderRadius: 8,
                          padding: '8px 10px',
                          marginTop: 4,
                          color: '#262626',
                          transition: 'background .15s, border-color .15s',
                        }}
                      >
                        <div
                          style={{
                            fontSize: 13, fontWeight: active ? 600 : 500,
                            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                          }}
                          title={entry.node.name}
                        >
                          {entry.node.name}
                        </div>
                        <div style={{ fontSize: 11, color: '#8c8c8c', marginTop: 3, display: 'flex', justifyContent: 'space-between' }}>
                          <span>{entry.node.device_ip || entry.node.zone || deviceTypeLabel(entry.node.device_type)}</span>
                          <span style={{ color: active ? '#1677ff' : '#bfbfbf' }}>{entry.items.length} 条</span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              )
            })}
          </div>

          {/* 右侧：所选设备的配置手册正文 */}
          <div
            style={{
              flex: 1, minWidth: 0, overflowY: 'auto',
              border: '1px solid #f0f0f0', borderRadius: 10, background: '#fff',
            }}
          >
            {selected && (
              <>
                <div
                  style={{
                    background: 'linear-gradient(135deg, #f0f5ff 0%, #ffffff 70%)',
                    borderBottom: '1px solid #f0f0f0',
                    padding: '16px 18px',
                    display: 'flex', alignItems: 'center', gap: 14,
                  }}
                >
                  <div
                    style={{
                      width: 44, height: 44, borderRadius: 10, flexShrink: 0,
                      background: `${layerColor}18`, color: layerColor,
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      fontSize: 14, fontWeight: 700, letterSpacing: 1,
                    }}
                  >
                    {deviceTypeLabel(selected.node.device_type).slice(0, 2)}
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <Typography.Text strong style={{ fontSize: 17, color: '#1f2329' }}>
                        {selected.node.name}
                      </Typography.Text>
                      <Tag color="blue" style={{ marginInlineEnd: 0 }}>{layerGroupName(selected.layer)}</Tag>
                      <Tag style={{ marginInlineEnd: 0 }}>{deviceTypeLabel(selected.node.device_type)}</Tag>
                    </div>
                    <div style={{ marginTop: 5, display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12, color: '#8c8c8c' }}>
                      {selected.node.device_ip && <span>管理 IP：{selected.node.device_ip}</span>}
                      {selected.node.zone && <span>区域：{selected.node.zone}</span>}
                      <span>{selected.items.length} 条配置 · {selectedSections.length} 个类别</span>
                    </div>
                  </div>
                  <Space size={6}>
                    <Button
                      size="small"
                      icon={<AimOutlined />}
                      onClick={() => { onLocate(selected.node.id); onClose() }}
                    >
                      定位设备
                    </Button>
                    <Button size="small" icon={<CopyOutlined />} onClick={copyDevice}>
                      复制配置
                    </Button>
                  </Space>
                </div>

                <div style={{ padding: '8px 18px 18px' }}>
                  {selectedSections.map((section) => {
                    const meta = CONFIG_CATEGORIES[section.category]
                    return (
                      <div key={section.category} style={{ marginTop: 12 }}>
                        <div
                          style={{
                            display: 'flex', alignItems: 'center', gap: 8,
                            marginBottom: 8, fontSize: 12, fontWeight: 600, color: '#595959',
                          }}
                        >
                          <Tag color={meta.color} style={{ marginInlineEnd: 0 }}>{meta.label}</Tag>
                          <span style={{ color: '#bfbfbf', fontWeight: 400 }}>{section.items.length} 项</span>
                        </div>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                          {section.items.map((item: ConfigItem) => (
                            <div
                              key={item.index}
                              style={{
                                display: 'flex', alignItems: 'flex-start', gap: 10,
                                background: '#fafafa', border: '1px solid #f0f0f0',
                                borderRadius: 8, padding: '10px 12px',
                              }}
                            >
                              <span
                                style={{
                                  width: 22, height: 22, borderRadius: 6, flexShrink: 0,
                                  background: '#e6f4ff', color: '#1677ff',
                                  fontSize: 12, fontWeight: 600,
                                  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                                }}
                              >
                                {item.index}
                              </span>
                              <div style={{ fontSize: 13.5, lineHeight: 1.9, color: '#262626', flex: 1, minWidth: 0 }}>
                                <RichConfigText text={item.text} />
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      <div style={{ fontSize: 11, color: '#8c8c8c', marginTop: 10 }}>
        为保持画布整洁，建议配置不在设备旁直接展示；可在右侧属性面板修改，导出 PNG 时配置手册会附在图纸末尾。
      </div>
    </Drawer>
  )
}
