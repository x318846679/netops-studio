"""配置分层加载与环境隔离测试。"""
from __future__ import annotations

import yaml

from app.core import config as config_module
from app.core.config import Settings, current_env, enforce_production_guards


def test_current_env_normalizes_aliases(monkeypatch):
    monkeypatch.setenv("NETOPS_ENV", "PROD")
    assert current_env() == "production"
    monkeypatch.setenv("NETOPS_ENV", "dev")
    assert current_env() == "development"
    monkeypatch.setenv("NETOPS_ENV", "testing")
    assert current_env() == "test"
    monkeypatch.delenv("NETOPS_ENV", raising=False)
    assert current_env() == "development"


def test_invalid_env_is_rejected(monkeypatch):
    monkeypatch.setenv("NETOPS_ENV", "staging")
    try:
        current_env()
    except ValueError:
        pass
    else:
        raise AssertionError("非法环境名应当直接报错，避免误用生产配置")


def test_layered_loading_and_env_override(tmp_path, monkeypatch):
    base = tmp_path / "base.yaml"
    base.write_text(yaml.safe_dump({
        "app": {"version": "1.0.0", "debug": False},
        "server": {"host": "127.0.0.1", "port": 8700},
        "logging": {"level": "INFO"},
    }), encoding="utf-8")
    local = tmp_path / "settings.yaml"
    local.write_text(yaml.safe_dump({
        "server": {"port": 8800},
    }), encoding="utf-8")
    env_file = tmp_path / "settings.test.yaml"
    env_file.write_text(yaml.safe_dump({
        "server": {"host": "0.0.0.0"},
        "logging": {"level": "WARNING"},
    }), encoding="utf-8")

    monkeypatch.setattr(config_module, "BASE_SETTINGS_FILE", base)
    monkeypatch.setattr(config_module, "SETTINGS_FILE", local)
    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    monkeypatch.setenv("NETOPS_ENV", "test")
    monkeypatch.setenv("NETOPS_SERVER_PORT", "9999")
    monkeypatch.setenv("NETOPS_CORS_ALLOW_ORIGINS", "https://a.example, https://b.example")

    cfg = Settings.load()
    assert cfg.environment == "test"
    assert cfg.app.version == "1.0.0"
    assert cfg.server.host == "0.0.0.0"   # 环境文件覆盖基线
    assert cfg.server.port == 9999        # 环境变量优先级最高
    assert cfg.logging.level == "WARNING"
    assert cfg.cors.allow_origins == ["https://a.example", "https://b.example"]


def test_production_guards(tmp_path, monkeypatch):
    monkeypatch.delenv("NETOPS_SECRET_KEY", raising=False)
    weak = Settings.model_validate({
        "environment": "production",
        "app": {"debug": False},
        "database": {"echo": False},
        "cors": {"allow_origins": ["https://netops.example.com"]},
        "security": {"secret_key": "short"},
    })
    try:
        enforce_production_guards(weak)
    except RuntimeError:
        pass
    else:
        raise AssertionError("生产环境弱密钥必须拒绝启动")

    monkeypatch.setenv("NETOPS_SECRET_KEY", "a-32-character-production-secret-key")
    good = Settings.model_validate({
        "environment": "production",
        "app": {"debug": False},
        "database": {"echo": False},
        "cors": {"allow_origins": ["https://netops.example.com"]},
        "security": {"secret_key": "short"},
    })
    enforce_production_guards(good)

    dev = Settings.model_validate({"environment": "development", "app": {"debug": True}})
    enforce_production_guards(dev)
