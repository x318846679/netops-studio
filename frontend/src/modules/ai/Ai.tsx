import { Alert, Typography } from 'antd'
import AiAssistant from '@/components/AiAssistant'

export default function Ai() {
  return (
    <div>
      <Typography.Title level={4}>AI 助手</Typography.Title>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="AI 可查询并直接增删改平台白名单数据，操作会写入审计日志；AI 不具备 SSH/Telnet、远程命令、采集或备份还原能力。"
      />
      <AiAssistant module="general" standalone />
    </div>
  )
}
