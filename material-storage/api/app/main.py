"""FastAPI app entry — lifespan + middleware + router wiring。

启动:
  uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

生产:
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.middleware.mcp_stats import MCPStatsMiddleware
from app.routers import (
    account_security,
    admin,
    approvals,
    asset_stats,
    assets,
    auth,
    baidu_backup,
    devices,
    directory,
    folders,
    groups,
    maintenance,
    notifications,
    password_reset,
    projects,
    request_links,
    risk,
    share,
    subscriptions,
    upload_stats,
    usage_stats,
    user_preferences,
    users,
)
from app.services.mcp_gate import mcp_gate, validate_gate_routes
from app.services.mcp_settings import McpSettingsService
from app.settings import get_settings

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log.info("starting material-storage-api", env=settings.env, version=__version__)

    # Phase B-2:wire 服务到 app.state
    from app.services.arq_pool import create_arq_pool
    from app.services.auth import create_auth_service
    from app.services.permissions import create_permissions_service
    from app.services.presign import PresignService

    app.state.permissions = await create_permissions_service(settings)
    app.state.presign = PresignService(settings)
    app.state.auth = await create_auth_service(settings)
    app.state.arq_pool = await create_arq_pool(settings)

    # 独立 redis client 给 maintenance banner 等轻量 KV 用(arq pool 不复用避免污染 queue keys)
    import redis.asyncio as redis_asyncio
    app.state.redis = redis_asyncio.from_url(str(settings.redis_url), decode_responses=True)

    # MCP 通道配置(DB 正本 + Redis mcp:flag + 进程内 5s 缓存;D5/D6)
    # 必须在 app.state.redis 之后构造:PAT 认证链第 1 步即读它
    app.state.mcp_settings = McpSettingsService(redis=app.state.redis)

    # #149 本地账号密码登录:密码哈希 + 登录限流(复用上面的 redis client)
    from app.services.local_auth import LocalAuthService
    app.state.local_auth = LocalAuthService(settings, app.state.redis)

    # 百度网盘备份(方案批次 1):启动断言 + token Fernet 加密 + 网盘 API 客户端(httpx 单例)
    settings.validate_baidu_settings()
    from app.services.baidu_client import BaiduNetdiskClient
    from app.services.token_crypto import TokenCryptoService
    app.state.token_crypto = TokenCryptoService(settings)
    app.state.baidu_client = BaiduNetdiskClient(settings)

    # 阿里云短信通道(手机绑定/短信找回密码,方案 §5.6/D17):AK/SK/签名任一缺失
    # 时 app.state.sms = None 属正常 —— 相关端点首步做 503「短信服务未配置」守卫
    # (守卫在 B2 的两个 router);SendSms 无幂等,服务内零自动重试
    from app.services.aliyun_sms import AliyunSmsService
    app.state.sms = AliyunSmsService(settings) if settings.aliyun_sms_enabled else None

    # MCP gate 启动自检:排除清单的 7 个路由模板必须存在(路由改名会让清单静默
    # 失效)。失败**只 log.error + PAT 一律 403**,绝不让 ms-api 启动失败 ——
    # 否则一次改名会让全站(含网页/App)崩溃循环,与「MCP 出问题不影响真人」相反。
    await validate_gate_routes(app)

    log.info("startup complete — permissions + presign + auth + arq + redis + mcp ready")

    yield

    log.info("shutting down")
    await app.state.permissions.close()
    await app.state.auth.close()
    await app.state.arq_pool.aclose()
    await app.state.redis.aclose()
    await app.state.baidu_client.close()
    # 短信通道未配置时 app.state.sms 为 None(方案 D17),守卫后释放连接池
    if app.state.sms is not None:
        await app.state.sms.aclose()


class _SpaStaticFiles(StaticFiles):
    """SPA 静态资源缓存策略(发版后用户停留在旧页面的根因即 index.html 被启发式缓存):

    - index.html → ``no-cache``:允许存但每次必须 revalidate(etag 命中即 304,代价小)
    - assets/*   → ``max-age=31536000, immutable``:文件名带内容指纹,可永久缓存
    - 其余        → 默认(etag 协商缓存)
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):
        resp = super().file_response(full_path, stat_result, scope, status_code)
        posix_path = str(full_path).replace("\\", "/")
        if posix_path.endswith(".html"):
            resp.headers["Cache-Control"] = "no-cache"
        elif "/assets/" in posix_path:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="material-storage API",
        description="医美素材库业务后端 — ADR-0005 / ADR-0006 Phase B",
        version=__version__,
        lifespan=lifespan,
    )

    # CORS(给业务前端 React 用)
    # 默认从 web_app_base_url derive 同源 origin;`allow_credentials=True` 时
    # CORS spec 不允许 `*` wildcard,所以 explicit list 是必须的
    from urllib.parse import urlparse
    if settings.cors_allow_origins:
        allow_origins = [o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()]
    else:
        parsed = urlparse(settings.web_app_base_url)
        allow_origins = [f"{parsed.scheme}://{parsed.netloc}"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # MCP 通道流量统计(纯 ASGI;只认 PAT 分支,按 mcp_reject_reason 分桶)
    app.add_middleware(MCPStatsMiddleware)

    # routers
    # ★ MCP 第六步两级并发闸(router 级 yield 依赖;session 请求 no-op)。
    #   **严禁挂 app 级**(会锁死 /healthz、/auth/local/login、/maintenance/banner);
    #   严禁给整个 auth router 挂(同上,/auth/local/login 会被挡死)——
    #   auth 只对 @router.get("/me") 单路由挂(in app/routers/auth.py)。
    #   PAT=D1 全账号身份,下列 router 的端点同样可被 PAT 直调:漏挂即出现
    #   「不过并发闸的 PAT 通道」。
    gate = [Depends(mcp_gate)]
    app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
    # 账号手机号绑定/换绑两端点(2026-11-20 手机绑定方案 §5.1/D18):登录态 +
    # require_session_auth(PAT 一律 403),PAT 通道已被守卫封死,无须 mcp_gate
    app.include_router(
        account_security.router, prefix="/api/v1/account", tags=["account"],
    )
    # 忘记密码(短信找回)公开两端点(方案 §5.1/D18):无鉴权依赖(照 maintenance
    # 公开声明先例),与 auth router 同挂 /api/v1/auth 前缀
    app.include_router(
        password_reset.router, prefix="/api/v1/auth", tags=["auth"],
    )
    app.include_router(projects.router, prefix="/api/v1/projects", tags=["projects"], dependencies=gate)
    app.include_router(folders.router, prefix="/api/v1/folders", tags=["folders"], dependencies=gate)
    app.include_router(assets.router, prefix="/api/v1/assets", tags=["assets"], dependencies=gate)
    app.include_router(
        approvals.router, prefix="/api/v1/approvals", tags=["approvals"], dependencies=gate,
    )
    app.include_router(users.router, prefix="/api/v1/users", tags=["users"], dependencies=gate)
    # 用户级偏好(2026-11-19 设置页「默认收拢全部文件夹」;鉴权与 /auth/me 同源,
    # PAT 可直调 → 照惯例挂并发闸,避免出现「不过并发闸的 PAT 通道」)
    app.include_router(
        user_preferences.router, prefix="/api/v1/me/preferences", tags=["me"],
        dependencies=gate,
    )
    app.include_router(groups.router, prefix="/api/v1/groups", tags=["groups"], dependencies=gate)
    app.include_router(share.router, prefix="/api/v1/share", tags=["share"], dependencies=gate)
    app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"], dependencies=gate)
    app.include_router(
        directory.router, prefix="/api/v1/admin/directory", tags=["directory"], dependencies=gate,
    )
    app.include_router(maintenance.router, prefix="/api/v1/maintenance", tags=["maintenance"])
    app.include_router(
        request_links.router, prefix="/api/v1/request-links", tags=["request-links"],
        dependencies=gate,
    )
    app.include_router(
        notifications.router, prefix="/api/v1/notifications", tags=["notifications"],
        dependencies=gate,
    )
    # 项目订阅(2026-12-03 订阅上传提醒;鉴权 get_current_user,PAT 可直调 →
    # 照惯例挂并发闸,避免出现「不过并发闸的 PAT 通道」)
    app.include_router(
        subscriptions.router, prefix="/api/v1/subscriptions", tags=["subscriptions"],
        dependencies=gate,
    )
    # 推送设备 token(2026-12-04 iOS APNs;鉴权 get_current_user,PAT 可直调 →
    # 照惯例挂并发闸,避免出现「不过并发闸的 PAT 通道」)
    app.include_router(
        devices.router, prefix="/api/v1/devices", tags=["devices"], dependencies=gate,
    )
    # 客户端使用统计(2026-10-27 usage-analytics;只读聚合,守门已放宽为
    # require_usage_stats_viewer:is_org_admin ∨ (stats_viewer ∧ usage_stats_viewer),
    # 2026-11-06 统计面板需求 §4.5;系统 admin 恒直通)
    app.include_router(
        usage_stats.router, prefix="/api/v1/admin/usage", tags=["usage-stats"], dependencies=gate,
    )
    # 文件上传数量统计(2026-11-06 stats-panel-upload-stats §4;按项目四分类计数 +
    # 汇总,守门 require_upload_stats_viewer:is_org_admin ∨ (stats_viewer ∧
    # upload_stats_viewer),系统 admin 恒直通)
    app.include_router(
        upload_stats.router, prefix="/api/v1/admin/stats", tags=["upload-stats"],
        dependencies=gate,
    )
    # 文件数量统计(2026-12-03 asset-count-stats §5;同一 service 双职责的无窗
    # 变体:无 date_from/date_to = 当前库存,不按 created_at 过滤、含全部历史;
    # 守门 require_upload_stats_viewer 合取口径完全沿用 uploads(系统 admin 恒
    # 直通,D1),分类 livp>口播>生活视频>图片 同口径(D3))
    app.include_router(
        asset_stats.router, prefix="/api/v1/admin/stats", tags=["asset-stats"],
        dependencies=gate,
    )
    # 登录风控(2026-10-28 risk-control-module-plan;锁列表 + 解 IP 锁,仅 system admin)
    app.include_router(risk.router, prefix="/api/v1/admin/risk", tags=["risk"], dependencies=gate)
    # 百度网盘备份(方案 §5.2;受 BAIDU_BACKUP_ENABLED 门控,未启用统一 404)
    app.include_router(
        baidu_backup.router, prefix="/api/v1/baidu", tags=["baidu-backup"], dependencies=gate,
    )

    @app.get("/healthz", tags=["meta"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    # static / uppy demo + web SPA fallback
    import pathlib

    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    static_dir = pathlib.Path(__file__).parent / "static"
    web_dir = static_dir / "web"

    # SPA 静态资源缓存策略:发版换的是 index.html 引用的带指纹 assets,若
    # index.html 被浏览器启发式缓存(无 Cache-Control 时约 last-modified 10%
    # 时长内不发 revalidate),用户会一直停在旧页面直到强刷。因此:
    #   index.html → no-cache(存但每次 revalidate,etag 命中 304 很快)
    #   assets/*   → immutable 永久缓存(内容变 = 指纹变,不会错配)
    @app.get("/static/web/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        target = (web_dir / full_path).resolve()
        # 防 path traversal
        if not str(target).startswith(str(web_dir.resolve())):
            raise HTTPException(status_code=400)
        if target.is_file():
            return FileResponse(target)
        idx = web_dir / "index.html"
        if not idx.exists():
            raise HTTPException(status_code=404, detail="web dist not deployed")
        return FileResponse(idx, headers={"Cache-Control": "no-cache"})

    # 无尾斜杠 root(/static/web)— StaticFiles 默认会 307 到 /static/web/,
    # 走到 nginx 时 Location 把 /ms-static/ 漏丢 + http 降级,导致 SPA basename 错位崩。
    # 直接返 index.html,浏览器 URL 保持在 /ms-static/web,react-router basename 仍匹配。
    @app.get("/static/web", include_in_schema=False)
    async def spa_root_no_slash():
        idx = web_dir / "index.html"
        if not idx.exists():
            raise HTTPException(status_code=404, detail="web dist not deployed")
        return FileResponse(idx, headers={"Cache-Control": "no-cache"})

    if static_dir.exists():
        app.mount("/static", _SpaStaticFiles(directory=str(static_dir), html=True), name="static")

    return app


app = create_app()
