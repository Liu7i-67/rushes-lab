"""项目订阅 CRUD — /api/v1/subscriptions(订阅上传提醒,2026-12-03)。

需求:`docs/qdev/2026-12-03-project-subscription-notify.md`(§5 接口契约,
F1-F7 / F16)。全部端点 ``get_current_user`` 认证 + mcp gate(main.py 挂载)。

契约要点(§5,错误一律裸 ``HTTPException(status, "message")``):
- GET  ````           → 本人全部订阅(含项目名/code),按创建时间倒序(F1);
- POST ````           → 1..50 个可见项目批量订阅,一项目一行(D2),
  全部校验通过才落库(单事务);同批重复 / 与库内重复 409(列首个冲突
  项目名);存量 + 新增 > 100 409(F6/D8);含 wecom 时 webhook 必填且
  强校验官方域名 + UUID key(D4 SSRF 面);可见性 = 系统 admin 直通或
  visibility=public 或 FGA can_view,不可见/不存在/已删一律 404 反探测(F7);
- PATCH ``/{id}``     → 仅本人;可改 channels 与 webhook,不可改项目(F4);
  至少一项;联动校验按「实际提供的字段」合并库内值后做(§8 测试 4:
  去掉 wecom 后库内 webhook 原样保留,不按 POST 全量口径误拦);
- DELETE ``/{id}``    → 仅本人,204(F5)。
- 增/改/删各写一条审计 ``subscription_changed``
  (details.action=created/updated/deleted,F16;actor=当前用户)。

上传触发的去重/扇出/权限复核在 app/services/subscription_notify.py(本模块
只管 CRUD;通知写入口由 assets.complete_upload 与 baidu worker 调用)。
"""
from __future__ import annotations

import logging
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.tables import Project, ProjectSubscription
from app.deps import (
    CurrentUser,
    get_audit,
    get_current_user,
    get_is_system_admin,
    get_permissions,
)
from app.models import SubscriptionCreateIn, SubscriptionOut, SubscriptionUpdateIn
from app.services.audit import AuditService
from app.services.permissions import PermissionsService

log = logging.getLogger(__name__)
router = APIRouter()

# 每用户订阅上限(D8,对齐 PAT / 授权模板既有上限惯例;§5)
SUBSCRIPTION_LIMIT = 100

# 通知方式全集(F3:channels ⊆ {app, wecom} 非空)
VALID_CHANNELS: tuple[str, ...] = ("app", "wecom")

# D4:企微机器人 webhook 锁死官方域 + UUID key(用户可填任意 URL 是 SSRF 注入面)
# 结尾用 \Z 不用 $:Python 的 $ 允许在串尾换行前匹配,带尾部 \n 的 webhook 会
# "配置成功但永不到达"
_WECOM_WEBHOOK_RE = re.compile(
    r"^https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?"
    r"key=[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


# ─── 校验 helpers(422 全分支;§5)────────────────────────────────────────────
def _validate_channels(channels: list[str]) -> None:
    if not channels:
        raise HTTPException(422, "channels 不能为空")
    bad = [c for c in channels if c not in VALID_CHANNELS]
    if bad:
        raise HTTPException(422, f"channels 含非法值: {', '.join(bad)}(仅支持 app / wecom)")
    if len(set(channels)) != len(channels):
        raise HTTPException(422, "channels 存在重复项")


def _validate_webhook_format(webhook: str) -> None:
    if not _WECOM_WEBHOOK_RE.match(webhook):
        raise HTTPException(
            422, "wecom_webhook 格式不正确(须为企业微信群机器人官方地址:https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<UUID>)",
        )


def _validate_wecom_pair(channels: list[str], webhook: str | None) -> None:
    """POST 全量口径:channels 与 webhook 必须成对(F3/§5)。"""
    _validate_channels(channels)
    if "wecom" in channels and not webhook:
        raise HTTPException(422, "channels 含 wecom 时 wecom_webhook 必填")
    if webhook and "wecom" not in channels:
        raise HTTPException(422, "提供了 wecom_webhook 但 channels 不含 wecom")
    if webhook:
        _validate_webhook_format(webhook)


def _to_out(sub: ProjectSubscription, project: Project | None) -> SubscriptionOut:
    """行 → 响应(项目名/code 由 JOIN/主键查询回填;行随项目 CASCADE,正常恒命中)。"""
    return SubscriptionOut(
        id=sub.id,
        project_id=sub.project_id,
        project_name=project.name if project else "?",
        project_code=project.code if project else "?",
        channels=list(sub.channels),
        wecom_webhook=sub.wecom_webhook,
        created_at=sub.created_at,
        updated_at=sub.updated_at,
    )


async def _get_own_sub(
    db: AsyncSession, user_id: uuid.UUID, subscription_id: uuid.UUID,
) -> ProjectSubscription | None:
    """本人订阅行(不存在或非本人统一 None → 404 反探测,§5)。"""
    return (await db.execute(
        select(ProjectSubscription).where(
            ProjectSubscription.id == subscription_id,
            ProjectSubscription.user_id == user_id,
        ),
    )).scalar_one_or_none()


# ─── GET:本人订阅列表(F1)───────────────────────────────────────────────────
@router.get("", response_model=list[SubscriptionOut])
async def list_subscriptions(
    db: AsyncSession = Depends(get_db),  # noqa: B008  repo 全量同款
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> list[SubscriptionOut]:
    """本人全部订阅(含项目名/code),按创建时间倒序。"""
    res = await db.execute(
        select(ProjectSubscription, Project)
        .join(Project, Project.id == ProjectSubscription.project_id)
        .where(ProjectSubscription.user_id == user.id)
        .order_by(ProjectSubscription.created_at.desc(), ProjectSubscription.id.desc()),
    )
    return [_to_out(sub, project) for sub, project in res.all()]


# ─── POST:批量订阅(F2/F3/F6/F7)─────────────────────────────────────────────
@router.post("", response_model=list[SubscriptionOut], status_code=201)
async def create_subscriptions(
    body: SubscriptionCreateIn,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    audit: AuditService = Depends(get_audit),  # noqa: B008
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008
    is_system_admin: bool = Depends(get_is_system_admin),
) -> list[SubscriptionOut]:
    """批量订阅(1..50 项目,按项目拆行落库);全部校验通过才 commit(单事务)。"""
    _validate_wecom_pair(body.channels, body.wecom_webhook)
    channels = list(body.channels)
    # 请求内去重保序(dict.fromkeys):同批重复视为与库内重复同语义 → 409(§8 测试 1)
    ordered_ids = list(dict.fromkeys(body.project_ids))
    has_in_batch_dup = len(ordered_ids) != len(body.project_ids)

    # 可见性(F7):系统 admin 直通;否则一次 list_objects(can_view) 取可达集,
    # public 项目跳过 FGA(routers/projects.py 列表同口径);异常照 repo 惯例上抛
    visible: set[uuid.UUID] = set()
    if not is_system_admin:
        member_ids = await permissions.list_objects(
            user_subject=user.subject, relation="can_view", object_type="project",
        )
        visible = {uuid.UUID(s) for s in member_ids}

    projects: dict[uuid.UUID, Project] = {}
    for pid in ordered_ids:
        project = await db.get(Project, pid)
        # 已删除对所有人 404 深隐藏(F6.4/反探测);不可见同 404 不区分
        if project is None or project.deleted_at is not None:
            raise HTTPException(404, "project not found")
        if not is_system_admin and project.visibility != "public" and pid not in visible:
            raise HTTPException(404, "project not found")
        projects[pid] = project

    if has_in_batch_dup:
        raise HTTPException(409, f"subscription already exists: {projects[ordered_ids[0]].name}")

    existing = list((await db.execute(
        select(ProjectSubscription).where(
            ProjectSubscription.user_id == user.id,
            ProjectSubscription.project_id.in_(ordered_ids),
        ),
    )).scalars().all())
    if existing:
        first = next(
            (projects[s.project_id] for s in existing if s.project_id in projects),
            None,
        )
        raise HTTPException(409, f"subscription already exists: {first.name if first else ''}")

    total = (await db.execute(
        select(func.count()).select_from(ProjectSubscription)
        .where(ProjectSubscription.user_id == user.id),
    )).scalar_one()
    if total + len(ordered_ids) > SUBSCRIPTION_LIMIT:
        raise HTTPException(409, "subscription limit exceeded")

    rows = [
        ProjectSubscription(
            user_id=user.id, project_id=pid, channels=channels,
            wecom_webhook=body.wecom_webhook or None,  # 空串归一 NULL
        )
        for pid in ordered_ids
    ]
    db.add_all(rows)
    await db.commit()

    # F16:每行一条 created 审计(audit.write 自带 commit;批量 ≤50 条可接受)
    for row in rows:
        await audit.write(
            event_type="subscription_changed",
            actor_user_id=user.id,
            target_project_id=row.project_id,
            details={
                "action": "created", "project_id": str(row.project_id), "channels": channels,
            },
        )
    log.info("subscriptions created user=%s count=%d", user.id, len(rows))
    return [_to_out(row, projects[row.project_id]) for row in rows]


# ─── PATCH:改通知方式(F4)────────────────────────────────────────────────────
@router.patch("/{subscription_id}", response_model=SubscriptionOut)
async def update_subscription(
    subscription_id: uuid.UUID,
    body: SubscriptionUpdateIn,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    audit: AuditService = Depends(get_audit),  # noqa: B008
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> SubscriptionOut:
    """仅本人;channels / wecom_webhook 至少一项;不可改项目(删了重订)。"""
    sub = await _get_own_sub(db, user.id, subscription_id)
    if sub is None:
        raise HTTPException(404, "subscription not found")

    provided = body.model_fields_set
    if not provided:
        raise HTTPException(422, "channels 与 wecom_webhook 至少提供一项")

    # 合并语义:未提供(或显式 null)的 channels 取库内值;wecom_webhook
    # 显式 null = 清空
    new_channels = list(body.channels) if body.channels is not None else list(sub.channels)
    new_webhook = body.wecom_webhook if "wecom_webhook" in provided else sub.wecom_webhook
    _validate_channels(new_channels)
    if "wecom" in new_channels and not new_webhook:
        # channels 改后含 wecom 且(库内无 webhook 且请求未带)→ 422(§5)
        raise HTTPException(422, "channels 含 wecom 时 wecom_webhook 必填")
    if "wecom_webhook" in provided and body.wecom_webhook is not None:
        _validate_webhook_format(body.wecom_webhook)
        if "wecom" not in new_channels:
            raise HTTPException(422, "提供了 wecom_webhook 但 channels 不含 wecom")
    # channels 去掉 wecom 时库内 webhook **原样保留**(§8 测试 4;下次启用
    # wecom 需带合法 webhook,不留半失效状态)

    sub.channels = new_channels
    sub.wecom_webhook = new_webhook or None  # 显式清空 / 空串归一 NULL
    await db.commit()
    # updated_at 是 server onupdate(func.now()):UPDATE flush 后该列被标记
    # server-generated 过期,expire_on_commit=False 救不了它 —— 直接同步读
    # 会触发隐式 refresh → async 上下文 MissingGreenlet(P1 实测)。
    # INSERT 的 server_default 走 RETURNING 急加载(POST 不炸),UPDATE 必须
    # 显式 refresh 回读后再序列化。
    await db.refresh(sub)

    project = await db.get(Project, sub.project_id)
    await audit.write(
        event_type="subscription_changed",
        actor_user_id=user.id,
        target_project_id=sub.project_id,
        details={
            "action": "updated", "project_id": str(sub.project_id), "channels": new_channels,
        },
    )
    log.info("subscription updated user=%s sub=%s", user.id, sub.id)
    return _to_out(sub, project)


# ─── DELETE:退订(F5)─────────────────────────────────────────────────────────
@router.delete("/{subscription_id}", status_code=204)
async def delete_subscription(
    subscription_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    audit: AuditService = Depends(get_audit),  # noqa: B008
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> Response:
    """仅本人;204 无体。不存在 / 非本人统一 404 反探测。"""
    sub = await _get_own_sub(db, user.id, subscription_id)
    if sub is None:
        raise HTTPException(404, "subscription not found")
    project_id = sub.project_id
    await db.delete(sub)
    await db.commit()
    await audit.write(
        event_type="subscription_changed",
        actor_user_id=user.id,
        target_project_id=project_id,
        details={
            "action": "deleted", "project_id": str(project_id),
            "channels": list(sub.channels),
        },
    )
    log.info("subscription deleted user=%s sub=%s project=%s", user.id, sub.id, project_id)
    return Response(status_code=204)
