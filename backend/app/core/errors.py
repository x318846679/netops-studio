"""统一异常定义与错误响应结构。"""
from __future__ import annotations

from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import logger


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, detail: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail


class NotFoundError(AppError):
    def __init__(self, message: str = "资源不存在") -> None:
        super().__init__("NOT_FOUND", message, status.HTTP_404_NOT_FOUND)


class ConflictError(AppError):
    def __init__(self, message: str = "资源冲突", detail: Any = None) -> None:
        super().__init__("CONFLICT", message, status.HTTP_409_CONFLICT, detail)


class RevisionConflictError(ConflictError):
    """乐观锁冲突：拓扑已被其他会话修改，拒绝静默覆盖。"""

    def __init__(self, expected: int | None, current: int) -> None:
        super().__init__(
            "拓扑已被其他操作修改，请刷新后重试",
            detail={"code": "REVISION_CONFLICT", "expected_revision": expected, "current_revision": current},
        )
        self.code = "REVISION_CONFLICT"


class ForbiddenError(AppError):
    def __init__(self, message: str = "无权限执行此操作") -> None:
        super().__init__("FORBIDDEN", message, status.HTTP_403_FORBIDDEN)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "未登录或凭证无效") -> None:
        super().__init__("UNAUTHORIZED", message, status.HTTP_401_UNAUTHORIZED)


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.code, "message": exc.message, "detail": exc.detail},
    )


_FIELD_LABELS = {
    "title": "问题标题",
    "description": "问题描述",
    "requester": "联系人",
    "urgency": "紧急程度",
    "start_at": "开始时间",
    "end_at": "结束时间",
    "estimated_minutes": "预估工时",
    "assignee_id": "执行人",
}


def _friendly_validation_message(details: list[dict[str, object]]) -> str:
    """把字段级校验错误拼成用户能直接看懂的提示。"""
    parts: list[str] = []
    for item in details:
        loc = [
            str(part) for part in item.get("loc", [])
            if isinstance(part, str) and part not in {"body", "query", "path"}
        ]
        field = loc[-1] if loc else "参数"
        label = _FIELD_LABELS.get(field, field)
        ctx = item.get("ctx")
        ctx = ctx if isinstance(ctx, dict) else {}
        error_type = str(item.get("type", ""))
        if error_type == "missing":
            part = f"{label}不能为空"
        elif error_type == "string_too_short":
            part = f"{label}至少 {ctx.get('min_length', '1')} 个字符"
        elif error_type == "string_too_long":
            part = f"{label}最多 {ctx.get('max_length', '200')} 个字符"
        else:
            part = f"{label}{item.get('msg', '格式不正确')}"
        parts.append(part)
    if not parts:
        return "请求参数校验失败"
    return ("请求参数校验失败：" + "；".join(parts))[:200]


async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic 模型校验器抛出的 ValueError 会进入 error["ctx"]["error"]，
    # 该对象不可 JSON 序列化，必须转成字符串后再返回。
    details: list[dict[str, object]] = []
    for error in exc.errors():
        item: dict[str, object] = {
            "loc": list(error.get("loc", [])),
            "msg": str(error.get("msg", "")),
            "type": str(error.get("type", "")),
        }
        ctx = error.get("ctx")
        if ctx:
            item["ctx"] = {key: str(value) for key, value in ctx.items()}
        details.append(item)
    return JSONResponse(
        status_code=422,
        content={
            "code": "VALIDATION_ERROR",
            "message": _friendly_validation_message(details),
            "detail": details,
        },
    )


def is_sqlite_busy_error(exc: Exception) -> bool:
    """识别 SQLite 写锁冲突。

    SQLAlchemy 会把 ``sqlite3.OperationalError: database is locked`` 包装成
    ``sqlalchemy.exc.OperationalError``；用户侧需要的是「稍后重试/关闭占用程序」
    这样的明确提示，而不是无信息的 500。
    """
    orig = getattr(exc, "orig", None)
    message = str(orig or exc).lower()
    return any(
        marker in message
        for marker in (
            "database is locked",
            "database table is locked",
            "database schema is locked",
            "database is busy",
        )
    )


async def sqlalchemy_error_handler(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.exception("数据库异常: %s", exc)
    if is_sqlite_busy_error(exc):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "code": "DATABASE_BUSY",
                "message": (
                    "数据库正忙，请稍后重试；如持续出现，请关闭占用数据库的终端、"
                    "采集任务或外部数据库工具"
                ),
                "detail": None,
            },
        )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"code": "DATABASE_ERROR", "message": "数据库操作失败", "detail": None},
    )


async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("未处理异常: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"code": "INTERNAL_ERROR", "message": "服务器内部错误", "detail": None},
    )
