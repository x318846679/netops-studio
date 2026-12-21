import { Card, Empty, Tag } from 'antd'

interface Props {
  title: string
  phase: string
  description: string
}

export default function Placeholder({ title, phase, description }: Props) {
  return (
    <Card className="placeholder-card" title={title} extra={<Tag color="blue">{phase}</Tag>}>
      <Empty description={description} />
    </Card>
  )
}
