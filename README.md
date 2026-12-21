# NetOps Studio

> 企业网络拓扑与运维管理系统 —— 本地部署、开箱即用、无需外部中间件

[![CI](https://github.com/x318846679/netops-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/x318846679/netops-studio/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-1.0.0-blue.svg)](https://github.com/x318846679/netops-studio/releases/tag/v1.0.0)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)

NetOps Studio 把设备资产、网络拓扑、IP 地址管理、配置备份、远程运维、工单与项目管理集中在一个 Web 应用中。后端基于 FastAPI + SQLite，前端基于 React + Ant Design，由 FastAPI 统一托管前端产物。不依赖 Docker、Redis、PostgreSQL 或消息队列，适合内部小团队本地部署。

## 功能特性

**网络基础设施**

- **设备资产**：设备 CRUD、接口管理、配置解析、CSV 批量导入（预览校验 + 凭据加密入库）
- **站点与机房机柜**：站点关联统计、机柜 U 位视图、上架/下架、PDU 与容量保护
- **网络拓扑**：Cytoscape 画布、设备/点位/分组/打印机节点、ELK 自动布局、版本快照、接口面板
- **室内平面图**：简易 CAD 绘图、图标点位、设备/打印机关联、PNG 导出
- **IPAM**：网段/IPv4/IPv6、VLAN/VRF、IP 分配与归属编辑、CSV 导入导出、冲突检测、ARP 在线探测
- **链路管理**：链路 CRUD、故障生命周期、冗余分析与拓扑联动

**运维与安全**

- **远程运维**：SSH/Telnet 凭据、在线终端（xterm.js）、H5 RDP 网关、设备终端抽屉
- **配置备份**：配置版本链、SHA-256 去重、差异比对、批量采集（仅允许只读命令）
- **数据备份**：数据库/全量归档、站点共享目录、定时备份与还原保护
- **打印机管理**：多品牌状态采集、告警耗材、驱动库、巡检报告、AI 诊断与 OID 兼容探测

**协作与管理**

- **IT 项目管理**：任务、SLA、状态流转矩阵、父子任务/依赖/关键路径、甘特图与排期健康度
- **IT 工单**：工单流程、企微智能表格同步、游客报单入口
- **周期任务打卡**、**AI 助手**（各模块上下文注入与平台数据操作工具）、**系统管理**（RBAC / 审计 / 模块发布）
- **免登录公开首页**：管理员显式开启的内容对外展示，含公开工单看板

## 技术栈

| 层次 | 技术 |
|---|---|
| 后端 | Python 3.12、FastAPI、Uvicorn、SQLAlchemy 2.x、Pydantic 2.x、PyJWT、bcrypt、paramiko |
| 数据库 | SQLite（WAL、外键约束、`busy_timeout`），数据文件 `data/netops.db` |
| 前端 | React 18、TypeScript、Vite 6、Ant Design 5、React Router、Axios |
| 可视化 | Cytoscape + ELK.js（拓扑）、xterm.js（终端）、guacamole-common-js（RDP） |
| 辅助 | Node.js RDP 网关（`backend/rdp-gateway/`）；进程内后台调度线程，无外部调度依赖 |

## 快速开始

### 环境要求

- Python 3.12
- Node.js 24 + npm（仅前端开发/构建需要）
- Windows 或 Linux / macOS

### 一键启动

**Windows**：双击项目根目录的 `start-windows.bat`，脚本会自动创建虚拟环境、安装依赖并启动服务。

**Linux / macOS**：

```bash
chmod +x start-linux.sh
./start-linux.sh
```

启动后访问 `http://127.0.0.1:8700`。首次启动默认管理员账号：

| 用户名 | 密码 |
|---|---|
| `admin` | `Admin@12345` |

**登录后请立即修改密码**（右上角头像 → 修改密码）。可通过环境变量 `NETOPS_ADMIN_USER` / `NETOPS_ADMIN_PASSWORD` 在首次启动前自定义管理员账号。

API 文档：`http://127.0.0.1:8700/api/docs`

### 开发模式（前后端热更新）

```bash
# 终端 1：后端
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt   # Linux/macOS: .venv/bin/python
.venv/Scripts/python.exe run.py

# 终端 2：前端
cd frontend
npm install
npm run dev     # http://127.0.0.1:5173，已配置 /api 代理
```

## 配置

配置从 `config/settings.example.yaml` 复制到 `config/settings.yaml` 后修改，支持环境变量覆盖。通过 `NETOPS_ENV` 选择环境档位（`development` / `test` / `production`），环境模板见 `config/settings.*.example.yaml`。

| 环境变量 | 作用 |
|---|---|
| `NETOPS_ENV` | 环境档位，默认 `development` |
| `NETOPS_SECRET_KEY` | JWT 签名密钥（**生产环境必设**，至少 32 字符） |
| `NETOPS_DB_PATH` | 数据库文件路径 |
| `NETOPS_ADMIN_USER` / `NETOPS_ADMIN_PASSWORD` | 首次启动创建的管理员账号 |
| `NETOPS_CREDENTIAL_KEY_PATH` | SSH 凭据主密钥文件路径 |
| `NETOPS_AI_API_KEY` | 大模型 API Key（优先级高于页面配置，不写入配置文件） |
| `NETOPS_CORS_ALLOW_ORIGINS` | 生产环境允许的跨域来源，逗号分隔 |

生产环境启动时会校验：弱密钥、`debug=true`、数据库 `echo=true`、未配置 CORS 均会拒绝启动。

## 项目结构

```text
NetOps-Studio/
├── backend/
│   ├── app/              # api / schemas / services / models / security / audit
│   ├── alembic/          # 数据库迁移配置
│   ├── tests/            # pytest 测试
│   ├── rdp-gateway/      # Node H5 RDP 网关
│   └── run.py            # Uvicorn 启动入口
├── frontend/src/         # 前端源码（modules/ 按业务模块划分）
├── config/               # 配置模板（环境隔离）
├── resources/            # 图标、平面图底图、打印机驱动
├── scripts/              # 运维与验证脚本
├── data/                 # 运行时数据（已 gitignore）
├── start-windows.bat     # Windows 一键启动
└── start-linux.sh        # Linux 一键启动
```

## 测试与构建

```bash
# 一键验证（Windows: powershell -File scripts/verify.ps1）
bash scripts/verify.sh

# 或分别执行
cd backend
.venv/Scripts/python.exe -m pytest -q --tb=short -p no:logging

cd ../frontend
npx tsc -b --pretty false
npm test
npm run build
```

当前基线：后端 **450** 个测试通过，前端 **10** 个单元测试通过，类型检查与生产构建通过。CI 配置见 `.github/workflows/ci.yml`，在 push / PR 时执行相同流程。

## 安全须知

- 凭据主密钥在 Windows 下由 DPAPI 保护，其他平台为受限权限密钥文件；数据库仅保存 AES-GCM 密文。
- 生产部署必须通过 HTTPS 反向代理暴露服务，并覆盖默认 `secret_key` 与初始管理员口令。
- 数据库、备份、日志、AI/RDP 密钥、PID 文件均已加入 `.gitignore`，请勿提交到版本库。
- SSH/Telnet 采集通道仅允许只读命令，拒绝变更命令、命令拼接、重定向与非法管道段。

## 版本

当前版本 `1.0.0`（首个正式稳定版本），详见 [Releases](https://github.com/x318846679/netops-studio/releases)。
