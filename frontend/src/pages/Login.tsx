import { useState } from 'react'
import { Button, Card, Checkbox, Form, Input, Typography, message } from 'antd'
import { LockOutlined, UserOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { login } from '@/api/auth'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'

export default function LoginPage() {
  const [loading, setLoading] = useState(false)
  const setUser = useAuthStore((s) => s.setUser)
  const navigate = useNavigate()

  const onFinish = async (values: { username: string; password: string; remember: boolean }) => {
    setLoading(true)
    try {
      const result = await login(values.username, values.password)
      setUser(result.user)
      message.success(`欢迎回来，${result.user.display_name}`)
      navigate('/dashboard', { replace: true })
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="login-page">
      <Card className="login-card" variant="borderless">
        <div className="login-title">
          <h1>NetOps Studio</h1>
          <p>企业网络拓扑与运维管理系统</p>
        </div>
        <Form name="login" layout="vertical" onFinish={onFinish} initialValues={{ remember: true }} autoComplete="off">
          <Form.Item name="username" label="用户名" rules={[{ required: true, message: '请输入用户名' }]}>
            <Input prefix={<UserOutlined />} placeholder="用户名" size="large" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="密码" size="large" />
          </Form.Item>
          <Form.Item name="remember" valuePropName="checked">
            <Checkbox>记住登录状态</Checkbox>
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" size="large" block loading={loading}>登录</Button>
          </Form.Item>
        </Form>
        <Typography.Paragraph type="secondary" style={{ textAlign: 'center', fontSize: 12, marginBottom: 0 }}>
          首次启动默认账号 admin / Admin@12345，请登录后立即修改密码
        </Typography.Paragraph>
      </Card>
    </div>
  )
}
