import { Component, lazy, Suspense, useEffect, useState, type ComponentType, type ErrorInfo, type ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { Button, ConfigProvider, Result, Spin } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { useAuthStore } from '@/stores/auth'
import { darkTheme, lightTheme } from '@/theme'
import LoginPage from '@/pages/Login'
import PublicHome from '@/pages/PublicHome'
import MainLayout from '@/layouts/MainLayout'
import Dashboard from '@/modules/dashboard/Dashboard'

const CHUNK_RELOAD_KEY = 'netops_chunk_reload_at'

/** 构建更新后旧 index 可能引用已删除的 chunk；失败时强制刷新一次拿新入口。 */
function lazyWithRetry<T extends ComponentType<any>>(factory: () => Promise<{ default: T }>) {
  return lazy(async () => {
    try {
      return await factory()
    } catch (error) {
      try {
        const lastReload = Number(sessionStorage.getItem(CHUNK_RELOAD_KEY) ?? '0')
        if (Date.now() - lastReload > 10000) {
          sessionStorage.setItem(CHUNK_RELOAD_KEY, String(Date.now()))
          window.location.reload()
          return new Promise<never>(() => {})
        }
      } catch {
        // sessionStorage 不可用时直接抛给错误边界
      }
      throw error
    }
  })
}

// 非首屏模块按需加载，减小初始包体积
const Ai = lazyWithRetry(() => import('@/modules/ai/Ai'))
const Backups = lazyWithRetry(() => import('@/modules/backups/Backups'))
const Checkins = lazyWithRetry(() => import('@/modules/checkins/Checkins'))
const DataBackup = lazyWithRetry(() => import('@/modules/databackup/DataBackup'))
const Devices = lazyWithRetry(() => import('@/modules/devices/Devices'))
const Icons = lazyWithRetry(() => import('@/modules/icons/Icons'))
const FloorPlans = lazyWithRetry(() => import('@/modules/floorplans/FloorPlans'))
const Printers = lazyWithRetry(() => import('@/modules/printers/Printers'))
const PrinterSelfService = lazyWithRetry(() => import('@/modules/printers/PrinterSelfService'))
const Inventory = lazyWithRetry(() => import('@/modules/inventory/Inventory'))
const Ipam = lazyWithRetry(() => import('@/modules/ipam/Ipam'))
const Links = lazyWithRetry(() => import('@/modules/links/Links'))
const Racks = lazyWithRetry(() => import('@/modules/racks/Racks'))
const Remote = lazyWithRetry(() => import('@/modules/remote/Remote'))
const Sites = lazyWithRetry(() => import('@/modules/sites/Sites'))
const System = lazyWithRetry(() => import('@/modules/system/System'))
const Tasks = lazyWithRetry(() => import('@/modules/tasks/Tasks'))
const Tickets = lazyWithRetry(() => import('@/modules/tickets/Tickets'))
const Topology = lazyWithRetry(() => import('@/modules/topology/Topology'))

class AppErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`页面渲染失败: ${String(error)} | stack=${error?.stack} | component=${info.componentStack}`)
  }

  render() {
    if (this.state.error) {
      return (
        <Result
          status="error"
          title="页面加载失败"
          subTitle={this.state.error.message || '可能是前端版本已更新，请刷新页面重试'}
          extra={<Button type="primary" onClick={() => window.location.reload()}>刷新页面</Button>}
        />
      )
    }
    return this.props.children
  }
}

function RequireAuth({ children }: { children: React.ReactNode }) {
  const user = useAuthStore((s) => s.user)
  const loading = useAuthStore((s) => s.loading)
  if (loading) {
    return <div style={{ display: 'grid', placeItems: 'center', height: '100vh' }}><Spin size="large" /></div>
  }
  if (!user) return <Navigate to="/login" replace />
  return <>{children}</>
}

export default function App() {
  const restore = useAuthStore((s) => s.restore)
  const [dark, setDark] = useState(false)

  useEffect(() => { void restore() }, [restore])

  return (
    <ConfigProvider locale={zhCN} theme={dark ? darkTheme : lightTheme}>
      <AppErrorBoundary>
        <Suspense fallback={<div style={{ display: 'grid', placeItems: 'center', height: '100vh' }}><Spin size="large" /></div>}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            {/* 公开首页：免登录即可查看已发布模块（如 IT 项目管理进度） */}
            <Route path="/" element={<PublicHome />} />
            {/* 员工自助：扫码后免登录下载打印机一键直连配置包 */}
            <Route path="/printer-self-service/:id" element={<PrinterSelfService />} />
            <Route
              element={<RequireAuth><MainLayout dark={dark} onToggleTheme={() => setDark((v) => !v)} /></RequireAuth>}
            >
              <Route path="dashboard" element={<Dashboard />} />
              <Route path="topology" element={<Topology />} />
              <Route path="floorplans" element={<FloorPlans />} />
              <Route path="printers" element={<Printers />} />
              <Route path="devices" element={<Devices />} />
              <Route path="icons" element={<Icons />} />
              <Route path="sites" element={<Sites />} />
              <Route path="inventory" element={<Inventory />} />
              <Route path="ipam" element={<Ipam />} />
              <Route path="links" element={<Links />} />
              <Route path="rooms" element={<Navigate to="/racks" replace />} />
              <Route path="racks" element={<Racks />} />
              <Route path="remote" element={<Remote />} />
              <Route path="backups" element={<Backups />} />
              <Route path="data-backup" element={<DataBackup />} />
              <Route path="tasks" element={<Tasks />} />
              <Route path="checkins" element={<Checkins />} />
              <Route path="tickets" element={<Tickets />} />
              <Route path="ai" element={<Ai />} />
              <Route path="system" element={<System />} />
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Suspense>
      </AppErrorBoundary>
    </ConfigProvider>
  )
}
