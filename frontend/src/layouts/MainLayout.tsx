import { useEffect, useState } from 'react'
import { Avatar, Button, Dropdown, Grid, Input, Layout, Menu, Modal, Space, Tag, Tooltip, message } from 'antd'
import {
  CalendarOutlined, CloudServerOutlined, DatabaseOutlined, DeploymentUnitOutlined,
  DesktopOutlined, FileTextOutlined, HddOutlined, InboxOutlined, LinkOutlined, LogoutOutlined, MenuOutlined, MoonOutlined,
  ProjectOutlined, PrinterOutlined, RobotOutlined, SaveOutlined, SettingOutlined, SunOutlined, SwapOutlined,
  UserOutlined, EnvironmentOutlined,
} from '@ant-design/icons'
import type { MenuProps } from 'antd'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { changePassword, logout } from '@/api/auth'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'

const { Header, Sider, Content } = Layout

const navItems: MenuProps['items'] = [
  { key: '/dashboard', icon: <DesktopOutlined />, label: '首页仪表盘' },
  { key: '/topology', icon: <DeploymentUnitOutlined />, label: '网络拓扑' },
  { key: '/floorplans', icon: <ProjectOutlined />, label: '室内平面图' },
  { key: '/printers', icon: <PrinterOutlined />, label: '打印机管理' },
  { key: '/devices', icon: <CloudServerOutlined />, label: '设备资产' },
  { key: '/sites', icon: <EnvironmentOutlined />, label: '站点管理' },
  { key: '/inventory', icon: <InboxOutlined />, label: 'IT 物资出入库' },
  { key: '/ipam', icon: <DatabaseOutlined />, label: 'IP 地址管理' },
  { key: '/links', icon: <LinkOutlined />, label: '链路管理' },
  { key: '/racks', icon: <HddOutlined />, label: '机房机柜' },
  { key: '/remote', icon: <DesktopOutlined />, label: '远程运维' },
  { key: '/backups', icon: <SwapOutlined />, label: '配置备份' },
  { key: '/data-backup', icon: <SaveOutlined />, label: '数据备份' },
  { key: '/tasks', icon: <ProjectOutlined />, label: 'IT 项目管理' },
  { key: '/checkins', icon: <CalendarOutlined />, label: '周期任务打卡' },
  { key: '/tickets', icon: <FileTextOutlined />, label: 'IT 工单' },
  { key: '/ai', icon: <RobotOutlined />, label: 'AI 助手' },
  { key: '/system', icon: <SettingOutlined />, label: '系统管理' },
]

interface Props {
  dark: boolean
  onToggleTheme: () => void
}

export default function MainLayout({ dark, onToggleTheme }: Props) {
  const [collapsed, setCollapsed] = useState(false)
  const [pwOpen, setPwOpen] = useState(false)
  const [oldPw, setOldPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [saving, setSaving] = useState(false)
  const screens = Grid.useBreakpoint()
  const isMobile = !!(screens.xs || (screens.sm && !screens.md))
  const user = useAuthStore((s) => s.user)
  const setUser = useAuthStore((s) => s.setUser)
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => { setCollapsed(isMobile) }, [isMobile])

  const doLogout = () => {
    logout()
    setUser(null)
    navigate('/login', { replace: true })
  }

  const submitPassword = async () => {
    setSaving(true)
    try {
      await changePassword(oldPw, newPw)
      message.success('密码已修改，请使用新密码重新登录')
      setPwOpen(false)
      setOldPw('')
      setNewPw('')
      doLogout()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const userMenu: MenuProps['items'] = [
    { key: 'password', icon: <UserOutlined />, label: '修改密码', onClick: () => setPwOpen(true) },
    { type: 'divider', key: 'divider' },
    { key: 'logout', icon: <LogoutOutlined />, label: '退出登录', onClick: doLogout },
  ]

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {isMobile && !collapsed ? (
        <div
          key="scrim"
          className="app-mobile-scrim"
          onClick={() => setCollapsed(true)}
          aria-hidden="true"
        />
      ) : null}
      <Sider
        key="sider"
        collapsible
        collapsed={collapsed}
        onCollapse={setCollapsed}
        breakpoint="lg"
        collapsedWidth={isMobile ? 0 : 80}
        theme={dark ? 'dark' : 'light'}
        style={isMobile ? {
          position: 'fixed',
          top: 0,
          bottom: 0,
          left: 0,
          zIndex: 900,
          height: '100vh',
        } : undefined}
      >
        <div key="logo" className="app-logo" onClick={() => navigate('/')} style={{ cursor: 'pointer' }}>
          <span key="mark" className="mark">NO</span>
          {!collapsed && <span key="brand">NetOps Studio</span>}
        </div>
        <Menu
          key="nav-menu"
          mode="inline"
          theme={dark ? 'dark' : 'light'}
          items={navItems}
          selectedKeys={[location.pathname]}
          onClick={({ key }) => { navigate(key); if (isMobile) setCollapsed(true) }}
        />
      </Sider>
      <Layout key="content-layout">
        <Header key="header" className="app-header">
          <Space key="header-actions">
            {isMobile && (
              <Button
                key="menu-toggle"
                type="text"
                icon={<MenuOutlined />}
                aria-label="打开导航菜单"
                onClick={() => setCollapsed(false)}
              />
            )}
            <Tag key="version" color="blue">v0.1.0 · 第八阶段</Tag>
            <Tooltip key="theme" title={dark ? '切换浅色主题' : '切换深色主题'}>
              <Button
                type="text"
                icon={dark ? <SunOutlined /> : <MoonOutlined />}
                onClick={onToggleTheme}
              />
            </Tooltip>
          </Space>
          <Dropdown key="user-menu" menu={{ items: userMenu }} placement="bottomRight">
            <Space style={{ cursor: 'pointer' }}>
              <Avatar key="avatar" icon={<UserOutlined />} />
              <span key="name">{user?.display_name ?? user?.username}</span>
              {user?.is_superuser && <Tag key="admin" color="gold">管理员</Tag>}
            </Space>
          </Dropdown>
        </Header>
        <Content key="content" className="app-content"><Outlet /></Content>
      </Layout>
      <Modal
        key="password-modal"
        title="修改密码"
        open={pwOpen}
        onCancel={() => setPwOpen(false)}
        onOk={submitPassword}
        confirmLoading={saving}
        okText="确认修改"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input.Password placeholder="原密码" value={oldPw} onChange={(e) => setOldPw(e.target.value)} />
          <Input.Password placeholder="新密码（至少 8 位）" value={newPw} onChange={(e) => setNewPw(e.target.value)} />
        </Space>
      </Modal>
    </Layout>
  )
}
