"""订阅上传提醒 — 去重 + 扇出 + 权限复核(2026-12-03)。

需求:`docs/qdev/2026-12-03-project-subscription-notify.md`(F8-F12 / §7)。

数据流(方案 §3.4):
    上传完成(assets.complete_upload 的 BackgroundTask / workers.baidu_backup
    asset 落库 commit 后内联 await)
      └→ run_upload_alert_bg(asset_id)
           ├→ 加载 asset→folder→project(任一缺失/已删静默 return)
           ├→ Redis SETNX ``sub:alert:{project_id}`` EX 60 去重(F9/D3:
           │   项目级全局 60s 窗口,首个上传事件触发,窗口内后续吞掉;
           │   Redis 异常降级放行 = 不去重)
           ├→ 查该项目全部订阅 → 逐订阅者 can_view 复核(F12/D6:
           │   系统admin直通 或 public 或 FGA check;异常 fail-closed 跳过)
           ├→ app 渠道 → create_notification(kind=upload_alert, 不发邮件 D7)
           ├→ wecom 渠道 → send_wecom_text(首行文案 + 次行定位, D9)
           └→ 一条 notification_sent 审计(details 记 kind/收件人数/企微成败数)

**全程 best-effort**:自身只 log 不抛(上传主流程已 commit,提醒失败绝不
影响调用方);服务可在无 lifespan 上下文(api BackgroundTask / arq worker)
运行 —— PermissionsService 走模块级懒构造单例(lifespan 只在 api 进程构造
app.state,worker 进程无 request 上下文),FGA 调用异常一律视为无权跳过。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Asset, Folder, Project, ProjectSubscription
from app.services.audit import AuditService
from app.services.notifications import (
    KIND_UPLOAD_ALERT,
    _web_url,
    create_notification,
)
from app.services.permissions import PermissionsService
from app.services.wecom_webhook import send_wecom_text
from app.settings import get_settings

log = logging.getLogger(__name__)

# 同项目去重窗口秒数(F9:60s 内只提醒一次)
DEDUP_WINDOW_SECONDS = 60
# 项目名截断(D14:notifications.title 列 String(255),100 字符截断防溢出)
_PROJECT_NAME_MAX = 100


def _dedup_key(project_id: uuid.UUID) -> str:
    return f"sub:alert:{project_id}"


# ─── FGA 客户端(worker 无 lifespan,模块级懒构造单例;§7)───────────────────
_permissions_singleton: PermissionsService | None = None


def _get_permissions() -> PermissionsService:
    """懒构造 PermissionsService(仅 build ClientConfiguration,无网络 IO)。

    api 进程正常走 app.state.permissions(lifespan 构造);本单例只服务
    BackgroundTask / worker 的无 request 上下文。测试可 monkeypatch 本函数
    注入 stub。
    """
    global _permissions_singleton
    if _permissions_singleton is None:
        _permissions_singleton = PermissionsService(get_settings())
    return _permissions_singleton


async def run_upload_alert_bg(asset_id: str, redis_client: Any = None) -> None:
    """上传提醒入口(api BackgroundTask / baidu worker 内联 await 共用)。

    ``redis_client``:api 侧传 ``request.app.state.redis``;worker 侧传
    ``ctx.get("redis")``(runner.pool)。None/异常 = 降级不去重(F9)。
    """
    try:
        await _run_upload_alert(asset_id, redis_client)
    except Exception:
        log.exception("run_upload_alert_bg failed asset=%s", asset_id)


async def _run_upload_alert(asset_id: str, redis_client: Any) -> None:
    from app.db.session import get_sessionmaker

    async with get_sessionmaker()() as db:
        # ── 加载 asset→folder→project(任一缺失/已删 = 静默返回,F8/§7)─────
        asset = await db.get(Asset, uuid.UUID(asset_id))
        if asset is None or asset.deleted_at is not None:
            return
        folder = await db.get(Folder, asset.folder_id)
        if folder is None:
            return
        project = await db.get(Project, folder.project_id)
        if project is None or project.deleted_at is not None:
            return

        subs = list((await db.execute(
            select(ProjectSubscription)
            .where(ProjectSubscription.project_id == project.id)
            .order_by(ProjectSubscription.created_at.asc()),
        )).scalars().all())
        if not subs:
            return  # 无订阅者不消耗去重窗口(订阅后首个上传仍会提醒)

        # ── 去重:60s/项目 SETNX;不中 = 窗口内已有提醒 → 吞掉;异常降级放行 ──
        if redis_client is not None:
            try:
                acquired = await redis_client.set(
                    _dedup_key(project.id), "1", nx=True, ex=DEDUP_WINDOW_SECONDS,
                )
            except Exception as e:
                log.warning(
                    "upload alert dedup redis fail (degrade=send) project=%s: %s",
                    project.id, e,
                )
                acquired = True
            if not acquired:
                log.debug(
                    "upload alert dedup suppressed project=%s asset=%s", project.id, asset.id,
                )
                return

        await _fanout(db, project, folder, asset, subs)


async def _fanout(
    db: AsyncSession,
    project: Project,
    folder: Folder,
    asset: Asset,
    subs: list[ProjectSubscription],
) -> None:
    """逐订阅者权限复核 + 双渠道推送 + 一条 notification_sent 审计(§7/D10)。"""
    settings = get_settings()
    permissions = _get_permissions()
    title = f"你关注的「{project.name[:_PROJECT_NAME_MAX]}」有新素材上传"
    body = f"{asset.filename} 已上传至「{folder.name}」"
    link = _web_url(settings, "projects", str(project.id), "folders", str(folder.id))
    wecom_line2 = f"{asset.filename} · {folder.name}"

    app_recipients: list[str] = []
    served: set[uuid.UUID] = set()
    wecom_ok = 0
    wecom_total = 0
    for sub in subs:
        # F12/D6:提醒落库前重验 can_view(失去访问权后不再获知动态);
        # 失败/无权跳过该订阅者(fail-closed,见 _can_view)
        if not await _can_view(db, permissions, project, sub.user_id):
            continue
        if "app" in sub.channels:
            await create_notification(
                db, user_id=sub.user_id, kind=KIND_UPLOAD_ALERT,
                title=title, body=body, link=link,
                send_email=False,  # D7:上传高频,邮件即骚扰
            )
            app_recipients.append(str(sub.user_id))
            served.add(sub.user_id)
        if "wecom" in sub.channels and sub.wecom_webhook:
            wecom_total += 1
            # D9:text 类型,首行需求原文文案,次行「文件名 · 文件夹名」;
            # 失败仅 log 返回 False,不影响其他订阅者(F11)
            if await send_wecom_text(sub.wecom_webhook, f"{title}\n{wecom_line2}"):
                wecom_ok += 1
            served.add(sub.user_id)

    # 一条 notification_sent 审计收口(D10:扇出复用既有 event_type;
    # 自开 audit session 仿 workers/baidu_backup.write_audit,AuditService 自带 commit)
    from app.db.session import get_sessionmaker

    async with get_sessionmaker()() as audit_db:
        await AuditService(audit_db).write(
            event_type="notification_sent",
            actor_user_id=asset.uploader_id,
            target_project_id=project.id,
            target_asset_id=asset.id,
            details={
                "kind": KIND_UPLOAD_ALERT,
                "asset_id": str(asset.id),
                "folder_id": str(folder.id),
                "recipient_count": len(served),
                "app_recipient_count": len(app_recipients),
                "wecom_ok_count": wecom_ok,
                "wecom_total": wecom_total,
            },
        )


async def _can_view(
    db: AsyncSession,
    permissions: PermissionsService,
    project: Project,
    user_id: uuid.UUID,
) -> bool:
    """订阅者可见性复核(D6)—— 口径与 routers/projects.py 详情端点同构:
    系统 admin 直通 或 visibility=public 或 FGA can_view;任何异常 = 无权跳过
    (fail-closed:FGA 抖动宁漏提醒不越权)。"""
    try:
        if await _is_system_admin(db, permissions, user_id):
            return True
        if project.visibility == "public":
            return True
        return await permissions.check(
            user_subject=f"user:{user_id}",
            relation="can_view",
            object_type="project",
            object_id=str(project.id),
        )
    except Exception as e:
        log.warning(
            "upload alert can_view recheck fail (skip subscriber) user=%s project=%s: %s",
            user_id, project.id, e,
        )
        return False


async def _is_system_admin(
    db: AsyncSession, permissions: PermissionsService, user_id: uuid.UUID,
) -> bool:
    """系统 admin 判定(deps.get_is_system_admin 的无 request 版本)。"""
    from app.services.org import get_default_organization

    org = await get_default_organization(db)
    if not org:
        return False
    _, tenant_key = org
    return await permissions.is_org_admin(
        user_id=str(user_id), organization_tenant_key=tenant_key,
    )
