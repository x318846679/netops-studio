import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Col, Descriptions, Form, Input, Modal, Row, Select,
  Space, Statistic, Switch, Table, Tabs, Tag, Typography, message,
} from 'antd'
import {
  AuditOutlined, CheckCircleOutlined, CloudUploadOutlined,
  DeleteOutlined, EditOutlined, KeyOutlined, PlusOutlined, ReloadOutlined,
  SafetyCertificateOutlined, TeamOutlined, UserOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { systemApi } from '@/api/system'
import { apiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import type { User } from '@/types'
import type {
  AuditLogItem, PermissionItem, SystemOverview, SystemRole,
} from '@/types/system'

const { Text } = Typography

function formatTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '-' : date.toLocaleString('zh-CN')
}

function formatBytes(size: number | undefined): string {
  if (!size) return '0 B'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

export default function System() {
  const currentUser = useAuthStore((state) => state.user)
  const canAdmin = !!currentUser && (
    currentUser.is_superuser
    || currentUser.permissions.includes('*')
    || currentUser.permissions.includes('system:admin')
  )
  const canRead = canAdmin || !!currentUser?.permissions.includes('system:read')

  const [activeTab, setActiveTab] = useState('overview')
  const [overview, setOverview] = useState<SystemOverview | null>(null)
  const [health, setHealth] = useState<{ status: string; app: string; version: string } | null>(null)
  const [integrity, setIntegrity] = useState<string | null>(null)
  const [maintenanceLoading, setMaintenanceLoading] = useState(false)
  const [overviewLoading, setOverviewLoading] = useState(false)

  const [users, setUsers] = useState<User[]>([])
  const [roles, setRoles] = useState<SystemRole[]>([])
  const [permissions, setPermissions] = useState<PermissionItem[]>([])
  const [usersLoading, setUsersLoading] = useState(false)
  const [rolesLoading, setRolesLoading] = useState(false)

  const [auditRows, setAuditRows] = useState<AuditLogItem[]>([])
  const [auditTotal, setAuditTotal] = useState(0)
  const [auditLoading, setAuditLoading] = useState(false)
  const [auditPage, setAuditPage] = useState(1)
  const [auditPageSize, setAuditPageSize] = useState(20)
  const [auditKeyword, setAuditKeyword] = useState('')
  const [auditAction, setAuditAction] = useState('')
  const [auditResult, setAuditResult] = useState<string | undefined>()

  const [userModalOpen, setUserModalOpen] = useState(false)
  const [editingUser, setEditingUser] = useState<User | null>(null)
  const [userSaving, setUserSaving] = useState(false)
  const [userForm] = Form.useForm()

  const [resetTarget, setResetTarget] = useState<User | null>(null)
  const [resetSaving, setResetSaving] = useState(false)
  const [resetForm] = Form.useForm()

  const [roleModalOpen, setRoleModalOpen] = useState(false)
  const [editingRole, setEditingRole] = useState<SystemRole | null>(null)
  const [roleSaving, setRoleSaving] = useState(false)
  const [roleForm] = Form.useForm()

  const permissionGroups = useMemo(() => {
    const grouped = new Map<string, PermissionItem[]>()
    for (const permission of permissions) {
      const list = grouped.get(permission.module) ?? []
      list.push(permission)
      grouped.set(permission.module, list)
    }
    return [...grouped.entries()].sort(([left], [right]) => left.localeCompare(right))
  }, [permissions])

  const loadOverview = useCallback(async () => {
    setOverviewLoading(true)
    try {
      const [summary, status] = await Promise.all([systemApi.overview(), systemApi.health()])
      setOverview(summary)
      setHealth(status)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setOverviewLoading(false)
    }
  }, [])

  const loadUsers = useCallback(async () => {
    setUsersLoading(true)
    try {
      setUsers(await systemApi.users())
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setUsersLoading(false)
    }
  }, [])

  const loadRoles = useCallback(async () => {
    setRolesLoading(true)
    try {
      const [roleList, permissionList] = await Promise.all([
        systemApi.roles(), systemApi.permissions(),
      ])
      setRoles(roleList)
      setPermissions(permissionList)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setRolesLoading(false)
    }
  }, [])

  const fetchAudit = useCallback(async (
    page: number,
    pageSize: number,
    filters?: { keyword?: string; action?: string; result?: string },
  ) => {
    setAuditLoading(true)
    try {
      const keyword = filters?.keyword ?? auditKeyword
      const action = filters?.action ?? auditAction
      const result = filters?.result ?? auditResult
      const data = await systemApi.auditLogs({
        limit: pageSize,
        offset: (page - 1) * pageSize,
        keyword: keyword.trim() || undefined,
        action: action.trim() || undefined,
        result: result || undefined,
      })
      setAuditRows(data.items)
      setAuditTotal(data.total)
      setAuditPage(page)
      setAuditPageSize(pageSize)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setAuditLoading(false)
    }
  }, [auditAction, auditKeyword, auditResult])

  useEffect(() => {
    if (!canRead) return
    void loadOverview()
    void loadUsers()
    void loadRoles()
  }, [canRead, loadOverview, loadUsers, loadRoles])

  useEffect(() => {
    if (canRead && activeTab === 'audit') {
      void fetchAudit(1, auditPageSize)
    }
    // 只在进入审计页时首次加载，翻页/搜索由控件显式触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, canRead])

  const checkIntegrity = async () => {
    setMaintenanceLoading(true)
    try {
      const result = await systemApi.integrityCheck()
      setIntegrity(result.result)
      if (result.result === 'ok') message.success('数据库完整性检查通过')
      else message.error(`数据库完整性检查异常：${result.result}`)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setMaintenanceLoading(false)
    }
  }

  const backupDatabase = async () => {
    setMaintenanceLoading(true)
    try {
      const result = await systemApi.backup()
      message.success(`数据库已备份：${result.path}（${formatBytes(result.size)}）`)
      void loadOverview()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setMaintenanceLoading(false)
    }
  }

  const openUser = (target: User | null) => {
    setEditingUser(target)
    userForm.resetFields()
    if (target) {
      userForm.setFieldsValue({
        username: target.username,
        display_name: target.display_name,
        email: target.email ?? '',
        is_active: target.is_active,
        is_superuser: target.is_superuser,
        role_ids: target.roles.map((role) => role.id),
      })
    } else {
      userForm.setFieldsValue({
        username: '', display_name: '', email: '', password: '',
        is_active: true, is_superuser: false, role_ids: [],
      })
    }
    setUserModalOpen(true)
  }

  const submitUser = async () => {
    try {
      const values = await userForm.validateFields()
      setUserSaving(true)
      const base = {
        display_name: values.display_name?.trim() || '',
        email: values.email?.trim() || null,
        is_active: Boolean(values.is_active),
        is_superuser: Boolean(values.is_superuser),
        role_ids: values.role_ids ?? [],
      }
      if (editingUser) {
        await systemApi.updateUser(editingUser.id, base)
        message.success('用户已更新')
      } else {
        await systemApi.createUser({
          ...base,
          username: values.username.trim(),
          password: values.password,
        })
        message.success('用户已创建')
      }
      setUserModalOpen(false)
      await loadUsers()
      await loadOverview()
    } catch (error) {
      if (error instanceof Error) message.error(apiErrorMessage(error))
    } finally {
      setUserSaving(false)
    }
  }

  const removeUser = (target: User) => {
    Modal.confirm({
      title: `确认删除用户「${target.username}」？`,
      content: '删除后该账号将无法登录，历史审计记录会保留。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await systemApi.deleteUser(target.id)
          message.success('用户已删除')
          await loadUsers()
          await loadOverview()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const submitReset = async () => {
    if (!resetTarget) return
    try {
      const values = await resetForm.validateFields()
      setResetSaving(true)
      await systemApi.resetPassword(resetTarget.id, values.password)
      message.success(`用户「${resetTarget.username}」密码已重置`)
      setResetTarget(null)
    } catch (error) {
      if (error instanceof Error) message.error(apiErrorMessage(error))
    } finally {
      setResetSaving(false)
    }
  }

  const openRole = (target: SystemRole | null) => {
    setEditingRole(target)
    roleForm.resetFields()
    if (target) {
      roleForm.setFieldsValue({
        code: target.code,
        name: target.name,
        description: target.description ?? '',
        permission_ids: target.permissions.map((permission) => permission.id),
      })
    } else {
      roleForm.setFieldsValue({ code: '', name: '', description: '', permission_ids: [] })
    }
    setRoleModalOpen(true)
  }

  const submitRole = async () => {
    try {
      const values = await roleForm.validateFields()
      setRoleSaving(true)
      const permissionIds: number[] = values.permission_ids ?? []
      if (editingRole) {
        await systemApi.updateRole(editingRole.id, {
          name: values.name.trim(),
          description: values.description?.trim() || null,
          permission_ids: permissionIds,
        })
        message.success('角色权限已更新')
      } else {
        await systemApi.createRole({
          code: values.code.trim().toLowerCase(),
          name: values.name.trim(),
          description: values.description?.trim() || null,
          permission_ids: permissionIds,
        })
        message.success('角色已创建')
      }
      setRoleModalOpen(false)
      await loadRoles()
      await loadOverview()
    } catch (error) {
      if (error instanceof Error) message.error(apiErrorMessage(error))
    } finally {
      setRoleSaving(false)
    }
  }

  const removeRole = (target: SystemRole) => {
    Modal.confirm({
      title: `确认删除角色「${target.name}」？`,
      content: '仅未分配给任何用户的自定义角色可以删除。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await systemApi.deleteRole(target.id)
          message.success('角色已删除')
          await loadRoles()
          await loadOverview()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const userColumns: ColumnsType<User> = [
    {
      title: '用户名', dataIndex: 'username',
      render: (value: string, row) => (
        <Space>
          <span>{value}</span>
          {row.is_superuser && <Tag color="gold">超级管理员</Tag>}
        </Space>
      ),
    },
    { title: '显示名', dataIndex: 'display_name', render: (value: string) => value || '-' },
    { title: '邮箱', dataIndex: 'email', render: (value: string | null) => value || '-' },
    {
      title: '角色', dataIndex: 'roles',
      render: (value: User['roles']) => value.length
        ? <Space size={[0, 4]} wrap>{value.map((role) => <Tag key={role.id}>{role.name}</Tag>)}</Space>
        : '-',
    },
    {
      title: '状态', dataIndex: 'is_active', width: 90,
      render: (value: boolean) => <Tag color={value ? 'green' : 'default'}>{value ? '启用' : '停用'}</Tag>,
    },
    {
      title: '最近登录', dataIndex: 'last_login_at', width: 180,
      render: (value: string | null) => formatTime(value),
    },
    {
      title: '操作', key: 'action', width: canAdmin ? 220 : 90,
      render: (_: unknown, row) => (
        <Space size={0}>
          {canAdmin && (
            <>
              <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openUser(row)}>编辑</Button>
              <Button type="link" size="small" icon={<KeyOutlined />} onClick={() => { setResetTarget(row); resetForm.resetFields() }}>重置密码</Button>
              {row.id !== currentUser?.id && (
                <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeUser(row)} />
              )}
            </>
          )}
          {!canAdmin && <Text type="secondary">只读</Text>}
        </Space>
      ),
    },
  ]

  const roleColumns: ColumnsType<SystemRole> = [
    {
      title: '角色', dataIndex: 'name',
      render: (value: string, row) => (
        <Space>
          <span>{value}</span>
          {row.is_builtin && <Tag color="blue">内置</Tag>}
        </Space>
      ),
    },
    { title: '编码', dataIndex: 'code', render: (value: string) => <Text code>{value}</Text> },
    { title: '说明', dataIndex: 'description', render: (value: string | null) => value || '-' },
    { title: '权限数', dataIndex: 'permissions', width: 100, render: (value: PermissionItem[]) => `${value.length} 项` },
    {
      title: '操作', key: 'action', width: canAdmin ? 180 : 100,
      render: (_: unknown, row) => row.is_builtin
        ? <Text type="secondary">内置角色只读</Text>
        : canAdmin
          ? (
            <Space size={0}>
              <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openRole(row)}>编辑</Button>
              <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeRole(row)} />
            </Space>
          )
          : <Text type="secondary">只读</Text>,
    },
  ]

  const auditColumns: ColumnsType<AuditLogItem> = [
    { title: '时间', dataIndex: 'created_at', width: 180, render: (value: string) => formatTime(value) },
    { title: '用户', dataIndex: 'username', width: 130, render: (value: string | null) => value || '-' },
    { title: '动作', dataIndex: 'action', render: (value: string) => <Text code>{value}</Text> },
    {
      title: '对象', key: 'target',
      render: (_: unknown, row) => row.target_type
        ? `${row.target_type}${row.target_id ? ` #${row.target_id}` : ''}`
        : '-',
    },
    {
      title: '结果', dataIndex: 'result', width: 90,
      render: (value: string) => <Tag color={value === 'success' ? 'green' : 'red'}>{value === 'success' ? '成功' : '失败'}</Tag>,
    },
    { title: '来源 IP', dataIndex: 'client_ip', width: 140, render: (value: string | null) => value || '-' },
  ]

  const overviewTab = (
    <div>
      <Row gutter={[16, 16]}>
        <Col xs={12} md={6}>
          <Card size="small"><Statistic title="用户总数" value={overview?.users_total ?? 0} prefix={<UserOutlined />} suffix={`启用 ${overview?.users_active ?? 0}`} /></Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small"><Statistic title="角色" value={overview?.roles_total ?? 0} prefix={<TeamOutlined />} /></Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small"><Statistic title="权限项" value={overview?.permissions_total ?? 0} prefix={<SafetyCertificateOutlined />} /></Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small"><Statistic title="审计记录" value={overview?.audit_total ?? 0} prefix={<AuditOutlined />} /></Card>
        </Col>
      </Row>
      <Card size="small" title="运行与数据库" style={{ marginTop: 16 }} loading={overviewLoading}>
        <Descriptions column={{ xs: 1, md: 2 }} size="small">
          <Descriptions.Item label="应用">{health?.app ?? '-'}</Descriptions.Item>
          <Descriptions.Item label="版本">{health?.version ?? '-'}</Descriptions.Item>
          <Descriptions.Item label="健康状态">
            {health?.status === 'ok' ? <Tag color="green">正常</Tag> : <Tag color="red">异常</Tag>}
          </Descriptions.Item>
          <Descriptions.Item label="超级管理员">{overview?.superusers_total ?? 0} 个</Descriptions.Item>
          <Descriptions.Item label="数据库大小">{formatBytes(overview?.db_size)}</Descriptions.Item>
          <Descriptions.Item label="数据库路径" span={2}>
            <Text copyable={{ text: overview?.db_path ?? '' }}>{overview?.db_path ?? '-'}</Text>
          </Descriptions.Item>
        </Descriptions>
        <Space wrap style={{ marginTop: 16 }}>
          <Button icon={<ReloadOutlined />} onClick={() => void loadOverview()}>刷新状态</Button>
          <Button icon={<CheckCircleOutlined />} loading={maintenanceLoading} onClick={() => void checkIntegrity()}>
            完整性检查
          </Button>
          {canAdmin && (
            <Button type="primary" icon={<CloudUploadOutlined />} loading={maintenanceLoading} onClick={() => void backupDatabase()}>
              立即备份数据库
            </Button>
          )}
        </Space>
        {integrity && (
          <Alert
            style={{ marginTop: 12 }} showIcon
            type={integrity === 'ok' ? 'success' : 'error'}
            message={`完整性检查结果：${integrity}`}
          />
        )}
      </Card>
    </div>
  )

  const usersTab = (
    <Card
      size="small"
      title={`用户管理（${users.length}）`}
      extra={canAdmin ? <Button type="primary" icon={<PlusOutlined />} onClick={() => openUser(null)}>新建用户</Button> : null}
    >
      <Table
        dataSource={users} columns={userColumns} rowKey="id" size="middle"
        loading={usersLoading} pagination={{ pageSize: 10, showSizeChanger: true, showTotal: (total) => `共 ${total} 人` }}
        locale={{ emptyText: '暂无用户' }}
      />
    </Card>
  )

  const rolesTab = (
    <Card
      size="small"
      title={`角色与权限（${roles.length}）`}
      extra={canAdmin ? <Button type="primary" icon={<PlusOutlined />} onClick={() => openRole(null)}>新建角色</Button> : null}
    >
      <Table
        dataSource={roles} columns={roleColumns} rowKey="id" size="middle"
        loading={rolesLoading} pagination={false} locale={{ emptyText: '暂无角色' }}
      />
    </Card>
  )

  const auditTab = (
    <Card size="small" title="审计日志">
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          allowClear placeholder="搜索用户、动作、对象、IP 或变更内容" style={{ width: 360 }}
          value={auditKeyword}
          onChange={(event) => setAuditKeyword(event.target.value)}
          onSearch={() => void fetchAudit(1, auditPageSize)}
        />
        <Input
          allowClear placeholder="动作包含，如 system.user" style={{ width: 220 }}
          value={auditAction}
          onChange={(event) => setAuditAction(event.target.value)}
        />
        <Select
          allowClear placeholder="结果" style={{ width: 120 }}
          value={auditResult}
          onChange={setAuditResult}
          options={[{ value: 'success', label: '成功' }, { value: 'failed', label: '失败' }]}
        />
        <Button type="primary" onClick={() => void fetchAudit(1, auditPageSize)}>查询</Button>
        <Button onClick={() => {
          setAuditKeyword('')
          setAuditAction('')
          setAuditResult(undefined)
          void fetchAudit(1, auditPageSize, { keyword: '', action: '', result: '' })
        }}>重置</Button>
      </Space>
      <Table
        dataSource={auditRows} columns={auditColumns} rowKey="id" size="small" loading={auditLoading}
        pagination={{
          current: auditPage,
          pageSize: auditPageSize,
          total: auditTotal,
          showSizeChanger: true,
          pageSizeOptions: ['10', '20', '50', '100'],
          showTotal: (total) => `共 ${total} 条`,
          onChange: (page, pageSize) => void fetchAudit(page, pageSize),
        }}
        locale={{ emptyText: '暂无审计记录' }}
      />
    </Card>
  )

  if (!canRead) {
    return (
      <Card>
        <Alert
          type="warning" showIcon message="当前账号没有系统管理访问权限"
          description="系统管理需要 system:read 或 system:admin 权限，请联系系统管理员。"
        />
      </Card>
    )
  }

  return (
    <div>
      <Row align="middle" justify="space-between" style={{ marginBottom: 16 }}>
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>系统管理</Typography.Title>
          <Text type="secondary">用户、角色权限、审计日志与数据库维护</Text>
        </div>
        <Tag color={canAdmin ? 'green' : 'default'}>{canAdmin ? '可管理' : '只读'}</Tag>
      </Row>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          { key: 'overview', label: '概览', children: overviewTab },
          { key: 'users', label: '用户管理', children: usersTab },
          { key: 'roles', label: '角色权限', children: rolesTab },
          { key: 'audit', label: '审计日志', children: auditTab },
        ]}
      />

      <Modal
        title={editingUser ? `编辑用户 · ${editingUser.username}` : '新建用户'}
        open={userModalOpen}
        onCancel={() => setUserModalOpen(false)}
        onOk={() => void submitUser()}
        confirmLoading={userSaving}
        okText="保存"
        cancelText="取消"
        width={680}
        destroyOnHidden
      >
        <Form form={userForm} layout="vertical">
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="username" label="用户名" rules={[{ required: true, message: '请输入用户名' }]}>
                <Input disabled={!!editingUser} maxLength={64} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="display_name" label="显示名称">
                <Input maxLength={128} placeholder="如：张三" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="email" label="邮箱">
            <Input maxLength={255} placeholder="name@example.com" />
          </Form.Item>
          {!editingUser && (
            <Form.Item name="password" label="初始密码" rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}>
              <Input.Password placeholder="至少 8 位" />
            </Form.Item>
          )}
          <Form.Item name="role_ids" label="角色">
            <Select
              mode="multiple" allowClear placeholder="选择角色"
              options={roles.map((role) => ({ value: role.id, label: `${role.code} · ${role.name}` }))}
            />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="is_active" label="启用账号" valuePropName="checked">
                <Switch disabled={!!editingUser && editingUser.id === currentUser?.id} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item
                name="is_superuser" label="超级管理员" valuePropName="checked"
                extra={currentUser?.is_superuser ? '拥有全部权限，谨慎授予' : '只有超级管理员可以授予'}
              >
                <Switch disabled={!currentUser?.is_superuser || (!!editingUser && editingUser.id === currentUser.id)} />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Modal>

      <Modal
        title={`重置密码 · ${resetTarget?.username ?? ''}`}
        open={!!resetTarget}
        onCancel={() => setResetTarget(null)}
        onOk={() => void submitReset()}
        confirmLoading={resetSaving}
        okText="重置"
        cancelText="取消"
        destroyOnHidden
      >
        <Form form={resetForm} layout="vertical">
          <Form.Item name="password" label="新密码" rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}>
            <Input.Password placeholder="至少 8 位" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={editingRole ? `编辑角色 · ${editingRole.name}` : '新建角色'}
        open={roleModalOpen}
        onCancel={() => setRoleModalOpen(false)}
        onOk={() => void submitRole()}
        confirmLoading={roleSaving}
        okText="保存"
        cancelText="取消"
        width={820}
        destroyOnHidden
      >
        <Form form={roleForm} layout="vertical">
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="code" label="角色编码" rules={[{ required: true, message: '请输入角色编码' }]}>
                <Input disabled={!!editingRole} maxLength={64} placeholder="如：helpdesk" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="name" label="角色名称" rules={[{ required: true, message: '请输入角色名称' }]}>
                <Input maxLength={128} placeholder="如：服务台" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="description" label="说明">
            <Input maxLength={512} placeholder="角色用途说明" />
          </Form.Item>
          <Form.Item name="permission_ids" label="权限">
            <Checkbox.Group style={{ width: '100%' }}>
              <div style={{ maxHeight: 380, overflow: 'auto', display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                {permissionGroups.map(([module, items]) => (
                  <div key={module}>
                    <Text strong>{module}</Text>
                    <div style={{ marginTop: 6 }}>
                      {items.map((permission) => (
                        <div key={permission.id} style={{ marginBottom: 4 }}>
                          <Checkbox value={permission.id}>
                            <Text code>{permission.code}</Text> {permission.name}
                          </Checkbox>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </Checkbox.Group>
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
