"""测试夹具：使用隔离的临时 SQLite 数据库。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

TEST_DB = Path(tempfile.gettempdir()) / "netops_test.db"
CREDENTIAL_KEY_PATH = Path(tempfile.gettempdir()) / "netops_test_credentials" / "master.key"
os.environ["NETOPS_DB_PATH"] = str(TEST_DB)
os.environ["NETOPS_SECRET_KEY"] = "test-secret-key-for-netops-studio-2026-11-27"
os.environ["NETOPS_CREDENTIAL_KEY_PATH"] = str(CREDENTIAL_KEY_PATH)
os.environ["NETOPS_CREDENTIAL_KEY_SOURCE"] = "keyfile"

from app.core.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app import models  # noqa: E402,F401
from app.models.assets import Site  # noqa: E402
from app.services.auth_service import ensure_bootstrap_admin  # noqa: E402
from app.services.task_service import ensure_sla_policies  # noqa: E402
from app.services.schedule_service import ensure_working_calendars
from app.services.inventory_service import ensure_inventory_defaults  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def prepare_db():
    if TEST_DB.exists():
        TEST_DB.unlink()
    for suffix in ("-wal", "-shm"):
        p = Path(str(TEST_DB) + suffix)
        if p.exists():
            p.unlink()
    for key_path in (CREDENTIAL_KEY_PATH, Path(str(CREDENTIAL_KEY_PATH) + ".dpapi")):
        if key_path.exists():
            key_path.unlink()

    engine = create_engine(
        f"sqlite:///{TEST_DB}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = testing_session()
    ensure_bootstrap_admin(db)
    ensure_sla_policies(db)
    ensure_working_calendars(db)
    ensure_inventory_defaults(db)
    db.commit()
    if db.scalar(select(Site).where(Site.name == "总部机房")) is None:
        db.add(Site(name="总部机房", code="HQ", description="测试默认站点"))
        db.commit()
    db.close()

    def override_get_db():
        session = testing_session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def db_session():
    """暴露测试数据库会话，便于直接构造时间敏感的数据（如回拨 created_at）。"""
    from app.core.database import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def admin_token(client: TestClient) -> str:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]
