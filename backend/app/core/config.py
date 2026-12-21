"""配置加载：YAML 分层合并 + 环境变量覆盖。

环境由 ``NETOPS_ENV`` 选择：development（默认）/ test / production。
加载优先级（后者覆盖前者）：

1. 本文件内的 Pydantic 默认值
2. ``config/settings.example.yaml``（安全基线模板，随仓库提交）
3. ``config/settings.yaml``（本机配置，禁止提交）
4. ``config/settings.{env}.yaml``（环境专属本机配置，禁止提交）
5. ``NETOPS_*`` 环境变量

任何密钥都不写入仓库文件；生产环境必须显式提供 ``NETOPS_SECRET_KEY``。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = PROJECT_ROOT / "config"
SETTINGS_FILE = CONFIG_DIR / "settings.yaml"
BASE_SETTINGS_FILE = CONFIG_DIR / "settings.example.yaml"

ENV_ALIASES = {
    "dev": "development",
    "development": "development",
    "test": "test",
    "testing": "test",
    "prod": "production",
    "production": "production",
}
ENVIRONMENTS = ("development", "test", "production")


def current_env() -> str:
    """返回规范化后的环境名；非法值直接失败，避免误用生产配置。"""
    raw = os.environ.get("NETOPS_ENV", "development").strip().lower()
    if raw not in ENV_ALIASES:
        raise ValueError(
            f"NETOPS_ENV 取值非法：{raw!r}，可选 development / test / production"
        )
    return ENV_ALIASES[raw]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须是映射：{path}")
    return data


def _env_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _apply_env_overrides(data: dict[str, Any]) -> None:
    """把 NETOPS_* 环境变量写入配置树，统一由 Pydantic 完成类型转换。"""
    overrides: dict[tuple[str, str], Any] = {}
    for env_name, section, key in (
        ("NETOPS_SERVER_HOST", "server", "host"),
        ("NETOPS_SERVER_PORT", "server", "port"),
        ("NETOPS_LOG_LEVEL", "logging", "level"),
        ("NETOPS_LOG_DIR", "logging", "dir"),
        ("NETOPS_DB_ECHO", "database", "echo"),
        ("NETOPS_CREDENTIAL_KEY_PATH", "security", "credential_key_path"),
        ("NETOPS_AI_CONFIG_PATH", "ai", "config_path"),
        ("NETOPS_AI_BASE_URL", "ai", "base_url"),
        ("NETOPS_AI_MODEL", "ai", "model"),
        ("NETOPS_WECOM_TEXT_FIELD", "wecom", "text_field"),
    ):
        raw = os.environ.get(env_name)
        if raw is not None and raw.strip() != "":
            overrides[(section, key)] = raw.strip()
    for env_name, section, key in (
        ("NETOPS_APP_DEBUG", "app", "debug"),
        ("NETOPS_AI_ENABLED", "ai", "enabled"),
        ("NETOPS_WECOM_ENABLED", "wecom", "enabled"),
        ("NETOPS_WECOM_AUTO_SYNC", "wecom", "auto_sync_enabled"),
    ):
        value = _env_bool(env_name)
        if value is not None:
            overrides[(section, key)] = value
    for (section, key), value in overrides.items():
        data.setdefault(section, {})[key] = value
    origins = os.environ.get("NETOPS_CORS_ALLOW_ORIGINS", "").strip()
    if origins:
        data.setdefault("cors", {})["allow_origins"] = [
            item.strip() for item in origins.split(",") if item.strip()
        ]


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = "NetOps Studio"
    version: str = "1.0.0"
    debug: bool = False


class ServerSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8700


class DatabaseSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = "data/netops.db"
    echo: bool = False

    @property
    def resolved_path(self) -> Path:
        raw = os.environ.get("NETOPS_DB_PATH", self.path)
        path = Path(raw)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


class SecuritySettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    secret_key: str = "netops-studio-dev-secret-key-change-me"
    token_expire_minutes: int = Field(default=120, gt=0)
    algorithm: str = "HS256"
    credential_key_path: str = "data/credentials/master.key"

    @property
    def effective_secret_key(self) -> str:
        return os.environ.get("NETOPS_SECRET_KEY", self.secret_key)


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    level: str = "INFO"
    dir: str = "data/logs"

    @property
    def resolved_dir(self) -> Path:
        path = Path(self.dir)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path.mkdir(parents=True, exist_ok=True)
        return path


class CorsSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    allow_origins: list[str] = Field(default_factory=list)


class AiSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_tokens: int = Field(default=1200, gt=0)
    timeout_seconds: int = Field(default=60, gt=0)
    config_path: str = "data/ai_config.json"


class InventorySettings(BaseModel):
    """IT 物资出入库模块参数。"""

    model_config = ConfigDict(extra="ignore")

    #: 启动时是否灌入库存演示数据（分类 / 物料 / 初始入库流水）。
    #: 关闭后空库保持为空，由用户自行录入；需要演示数据时用
    #: ``scripts/seed_demo_data.py`` 手动灌入。
    seed_demo_data: bool = False


class WecomSettings(BaseModel):
    """企业微信智能表格 Webhook 参数；密钥只放本地配置，不写进源码。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    sheet_webhook: str = ""
    text_field: str = "f04Gwj"
    urgency_field: str = "ftk5Tx"
    status_field: str = "ftQMc5"
    start_field: str = "ffFwIh"
    end_field: str = "fWAhNr"
    assignee_field: str = "fn8TJd"
    minutes_field: str = "fO2vNx"
    merge_group_field: str = "fsMsqP"
    related_field: str = "fWKsGz"
    timeout_seconds: int = 15
    #: 定时自动推送到企业微信智能表格
    auto_sync_enabled: bool = True
    auto_sync_interval_minutes: int = Field(default=10, ge=1, le=1440)
    # 读取记录需要企业微信自建应用的 access_token 与文档标识
    corp_id: str = ""
    corp_secret: str = ""
    doc_id: str = ""
    sheet_id: str = ""

    @property
    def effective_webhook(self) -> str:
        return os.environ.get("NETOPS_WECOM_SHEET_WEBHOOK", self.sheet_webhook).strip()

    @property
    def effective_corp_id(self) -> str:
        return os.environ.get("NETOPS_WECOM_CORP_ID", self.corp_id).strip()

    @property
    def effective_corp_secret(self) -> str:
        return os.environ.get("NETOPS_WECOM_CORP_SECRET", self.corp_secret).strip()

    @property
    def effective_doc_id(self) -> str:
        return os.environ.get("NETOPS_WECOM_DOC_ID", self.doc_id).strip()

    @property
    def effective_sheet_id(self) -> str:
        return os.environ.get("NETOPS_WECOM_SHEET_ID", self.sheet_id).strip()


class TaskSettings(BaseModel):
    """IT 工作任务模块参数：SLA 计时口径与流程约束。"""

    model_config = ConfigDict(extra="ignore")

    #: SLA 工作时段起止（24 小时制，周一至周五生效）
    business_start_hour: int = Field(default=9, ge=0, le=23)
    business_end_hour: int = Field(default=18, ge=1, le=24)
    #: 响应时限过半时进入预警
    sla_response_warning_ratio: float = Field(default=0.5, gt=0, lt=1)
    #: 解决时限剩余比例低于该值时进入预警
    sla_resolution_warning_ratio: float = Field(default=0.25, gt=0, lt=1)
    #: 子任务最大层级深度（1 = 仅支持父-子两层，遵循 Asana 实践建议）
    max_subtask_depth: int = Field(default=1, ge=1, le=3)
    #: 进入「阻塞」状态时是否强制填写阻塞原因
    require_blocked_reason: bool = True


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    environment: str = Field(default_factory=current_env)
    app: AppSettings = Field(default_factory=AppSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    cors: CorsSettings = Field(default_factory=CorsSettings)
    ai: AiSettings = Field(default_factory=AiSettings)
    tasks: TaskSettings = Field(default_factory=TaskSettings)
    inventory: InventorySettings = Field(default_factory=InventorySettings)
    wecom: WecomSettings = Field(default_factory=WecomSettings)

    @classmethod
    def load(cls, path: Path | None = None, env: str | None = None) -> "Settings":
        env_name = env or current_env()
        data: dict[str, Any] = {}
        # 基线模板始终先加载；本机/环境配置只覆盖其中显式写出的字段。
        for candidate in (
            BASE_SETTINGS_FILE,
            SETTINGS_FILE,
            CONFIG_DIR / f"settings.{env_name}.yaml",
        ):
            data = _deep_merge(data, _read_yaml(candidate))
        if path is not None:
            data = _deep_merge(data, _read_yaml(path))
        data["environment"] = env_name
        _apply_env_overrides(data)
        return cls.model_validate(data)


# 开发占位密钥：生产环境禁止使用
INSECURE_SECRET_KEYS = {
    "",
    "secret",
    "changeme",
    "netops-studio-dev-secret-key-change-me",
    "please-generate-a-random-32-byte-secret-key",
}


def enforce_production_guards(cfg: "Settings | None" = None) -> None:
    """生产环境启动前的安全校验；开发环境不触发。"""
    cfg = cfg or settings
    if cfg.environment != "production":
        return
    problems: list[str] = []
    secret = cfg.security.effective_secret_key.strip()
    if secret in INSECURE_SECRET_KEYS or len(secret) < 32:
        problems.append("必须通过 NETOPS_SECRET_KEY 设置至少 32 字符的独立密钥")
    if cfg.app.debug:
        problems.append("生产环境不得开启 app.debug")
    if cfg.database.echo:
        problems.append("生产环境不得开启 database.echo")
    if not cfg.cors.allow_origins:
        problems.append("生产环境必须显式配置 cors.allow_origins")
    if problems:
        raise RuntimeError("生产环境配置不合规：" + "；".join(problems))


settings = Settings.load()
