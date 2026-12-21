import { useEffect, useState } from 'react'
import { Alert, Button, Card, Descriptions, Spin, Tag, Typography, message } from 'antd'
import { DownloadOutlined, PrinterOutlined } from '@ant-design/icons'
import { useParams } from 'react-router-dom'
import { printersApi } from '@/api/printers'
import { apiErrorMessage } from '@/api/client'
import type { PublicPrinter } from '@/types/printers'
import { PRINTER_STATUS_LABELS } from '@/types/printers'

export default function PrinterSelfService() {
  const { id } = useParams<{ id: string }>()
  const [printer, setPrinter] = useState<PublicPrinter | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    if (!id) return
    setLoading(true)
    printersApi.publicPrinter(Number(id))
      .then(setPrinter)
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [id])

  if (loading) return <div style={{ display: 'grid', placeItems: 'center', height: '60vh' }}><Spin size="large" /></div>

  if (!printer) {
    return <Card style={{ maxWidth: 720, margin: '48px auto' }}><Alert type="error" message="打印机不存在或已被移除" /></Card>
  }

  const connectUrl = `/api/v1/public/printers/${printer.id}/connect.ps1`

  return (
    <div style={{ maxWidth: 760, margin: '40px auto', padding: 16 }}>
      <Card>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
          <PrinterOutlined style={{ fontSize: 30, color: '#1677ff' }} />
          <div>
            <Typography.Title level={3} style={{ margin: 0 }}>{printer.name}</Typography.Title>
            <Typography.Text type="secondary">{printer.code} · {printer.location ?? '位置未登记'}</Typography.Text>
          </div>
          <div style={{ flex: 1 }} />
          <Tag color={printer.status === 'online' ? 'green' : printer.status === 'error' ? 'red' : 'default'}>
            {PRINTER_STATUS_LABELS[printer.status] ?? printer.status}
          </Tag>
        </div>

        <Descriptions bordered size="small" column={2}>
          <Descriptions.Item label="品牌型号">{printer.brand ?? '-'} {printer.model ?? ''}</Descriptions.Item>
          <Descriptions.Item label="IP 地址">{printer.ip}</Descriptions.Item>
          <Descriptions.Item label="已绑定驱动">{printer.driver?.name ?? '暂无，请联系管理员'}</Descriptions.Item>
          <Descriptions.Item label="状态">{PRINTER_STATUS_LABELS[printer.status] ?? printer.status}</Descriptions.Item>
        </Descriptions>

        <Alert style={{ marginTop: 20 }} type="info" showIcon
          message="一键直连（无需共享电脑）"
          description={
            <>
              下载配置脚本后，右键选择「使用 PowerShell 以管理员身份运行」，脚本会自动创建 TCP/IP 端口、安装驱动、添加打印机并设为默认。
              如提示驱动缺失，请联系管理员在「品牌驱动库」上传对应驱动包。
            </>
          } />

        <div style={{ marginTop: 20 }}>
          <Button type="primary" icon={<DownloadOutlined />} href={connectUrl}>
            下载一键直连配置包
          </Button>
          {printer.driver && (
            <Button style={{ marginLeft: 12 }} icon={<DownloadOutlined />}
              href={printersApi.driverDownloadUrl(printer.driver.id)}>
              下载驱动包（{printer.driver.file_name}）
            </Button>
          )}
        </div>
      </Card>
    </div>
  )
}
