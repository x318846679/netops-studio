import { Tag, Tooltip } from 'antd'
import { SLA_STATUS_META } from '@/types/tasks'
import type { SlaStatus } from '@/types/tasks'

interface Props {
  status: SlaStatus | null | undefined
  /** 附加说明，例如剩余时间 */
  hint?: string
}

/** SLA 状态徽标：正常 / 临近超时 / 已超期 / 已达成 */
export default function SlaBadge({ status, hint }: Props) {
  if (!status) return null
  const meta = SLA_STATUS_META[status]
  if (!meta) return null
  const tag = <Tag color={meta.color} style={{ marginInlineEnd: 0 }}>{meta.label}</Tag>
  return hint ? <Tooltip title={hint}>{tag}</Tooltip> : tag
}
