"""NetOps Studio 后端应用入口。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import api_router
from app.core.config import PROJECT_ROOT, enforce_production_guards, settings
from app.core.database import get_db, init_db
from app.core.errors import (
    AppError,
    app_error_handler,
    sqlalchemy_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.core.logging import logger
from app.services.auth_service import ensure_bootstrap_admin
from app.services.task_service import ensure_sla_policies
from app.services.schedule_service import ensure_working_calendars
from app.services.inventory_service import ensure_inventory_defaults
from app.services.arp_scheduler import start_scheduler, stop_scheduler
from app.services.backup_scheduler import start_scheduler as start_backup_scheduler, stop_scheduler as stop_backup_scheduler
from app.services.ticket_wecom_scheduler import (
    start_scheduler as start_ticket_wecom_scheduler,
    stop_scheduler as stop_ticket_wecom_scheduler,
)
from app.services.printer_scheduler import (
    start_scheduler as start_printer_scheduler,
    stop_scheduler as stop_printer_scheduler,
)

DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
ICONS_DIR = PROJECT_ROOT / "resources" / "icons"
FLOORPLANS_DIR = PROJECT_ROOT / "resources" / "floorplans"
# 图标/底图目录必须存在：发行版若只拷贝了部分资源，缺失时创建空目录，
# 保证 /icons 路由始终挂载。否则请求会落到 SPA fallback 返回 HTML，
# 浏览器 <img> 无法解析即显示破图（alt 文本）。
ICONS_DIR.mkdir(parents=True, exist_ok=True)
FLOORPLANS_DIR.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    enforce_production_guards()
    # 网关密钥必须最早期就绪：后端通常先于 rdp-gateway 启动，若等到首次签发 token
    # 才创建，网关会因 data/rdp_gateway.key 不存在而 ENOENT 退出。
    from app.services.rdp_gateway_service import get_or_create_gateway_key

    get_or_create_gateway_key()
    init_db()
    gen = get_db()
    db = next(gen)
    try:
        ensure_bootstrap_admin(db)
        ensure_sla_policies(db)
        ensure_working_calendars(db)
        if settings.inventory.seed_demo_data:
            ensure_inventory_defaults(db)
        db.commit()
    finally:
        gen.close()
    logger.info("%s %s 已启动", settings.app.name, settings.app.version)
    start_scheduler()
    start_backup_scheduler()
    start_ticket_wecom_scheduler()
    start_printer_scheduler()
    yield
    stop_scheduler()
    stop_backup_scheduler()
    stop_ticket_wecom_scheduler()
    stop_printer_scheduler()
    logger.info("%s 已停止", settings.app.name)


app = FastAPI(
    title=settings.app.name,
    version=settings.app.version,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/openapi.json",
)

# 中间件（必须在路由之前注册）
@app.middleware("http")
async def cors_middleware(request: Request, call_next):
    if request.method == "OPTIONS":
        return JSONResponse(content={}, status_code=204)
    response = await call_next(request)
    origin = request.headers.get("origin", "")
    if origin in settings.cors.allow_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,PATCH,DELETE,OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Authorization,Content-Type"
    return response


# 异常处理
app.add_exception_handler(AppError, app_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(SQLAlchemyError, sqlalchemy_error_handler)
app.add_exception_handler(Exception, unhandled_error_handler)

# API 路由（优先于静态资源）
app.include_router(api_router)

# 图标静态托管（无条件挂载；目录已在上方确保存在）
app.mount("/icons", StaticFiles(directory=str(ICONS_DIR)), name="icons")

# 室内平面图底图静态托管
app.mount("/floorplans", StaticFiles(directory=str(FLOORPLANS_DIR)), name="floorplans")


@app.get("/health", tags=["健康检查"], include_in_schema=False)
def root_health() -> dict[str, str]:
    return {"status": "ok"}


# 前端静态资源：显式挂载 /assets，根路径用 SPA fallback（不吞掉 API 路由）
# 注意：SPA fallback 必须无条件注册。原先以 dist 是否存在作为注册条件，发行版中若后端
# 先于 dist 就绪启动（或 dist 被清理），根路径将没有任何路由匹配，FastAPI 直接返回裸
# {"detail":"Not Found"}。现在改为运行时判断，缺失时给出可操作的提示页。
assets_dir = DIST_DIR / "assets"
if assets_dir.exists():
    class ImmutableAssets(StaticFiles):
        """带 hash 的构建产物可长缓存；避免旧 index 引用已被替换的 chunk。"""

        async def get_response(self, path: str, scope):
            try:
                response = await super().get_response(path, scope)
            except StarletteHTTPException as exc:
                if exc.status_code == 404 and path.endswith(".js"):
                    # 旧标签页仍引用已删除的异步 chunk 时，触发整页刷新拿最新入口，避免白屏
                    reload_script = (
                        "(function(){try{var k='netops_asset_reload_at',"
                        "t=Number(sessionStorage.getItem(k)||0);"
                        "if(Date.now()-t>5000){sessionStorage.setItem(k,String(Date.now()));"
                        "location.reload();}}catch(e){}})();"
                    )
                    return Response(
                        reload_script,
                        media_type="application/javascript",
                        headers={"Cache-Control": "no-store"},
                    )
                raise
            if response.status_code == 200:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response

    app.mount("/assets", ImmutableAssets(directory=str(assets_dir)), name="assets")

NO_CACHE_HEADERS = {"Cache-Control": "no-cache, no-store, must-revalidate"}


@app.get("/{full_path:path}", include_in_schema=False)
def spa_fallback(full_path: str):
    # API / 图标 / 健康检查路径不应落到这里
    if full_path.startswith(("api/", "icons/", "floorplans/", "health")):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    index_file = DIST_DIR / "index.html"
    if not index_file.is_file():
        return HTMLResponse(
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<title>NetOps Studio</title></head><body style='font-family:sans-serif;padding:48px'>"
            "<h2>前端资源尚未构建</h2>"
            "<p>后端已正常运行，但未找到 <code>frontend/dist/index.html</code>。</p>"
            "<p>请在项目根目录执行 <code>cd frontend && npm run build</code> "
            "生成前端产物后刷新本页。</p></body></html>",
            status_code=503,
        )
    target = DIST_DIR / full_path
    if full_path and target.is_file() and DIST_DIR in target.resolve().parents:
        if target.name == "index.html":
            return FileResponse(target, headers=NO_CACHE_HEADERS)
        return FileResponse(target)
    # 入口 HTML 绝不缓存：重新构建后浏览器必须拿到新的 chunk 清单
    return FileResponse(index_file, headers=NO_CACHE_HEADERS)
