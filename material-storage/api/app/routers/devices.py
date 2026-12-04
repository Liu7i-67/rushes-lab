"""推送设备 token 管理 — /api/v1/devices(iOS APNs 系统推送,2026-12-04)。

职责:
- POST   /push-token — App 登录 / 启动时上报 device token,幂等 upsert:
  (platform, token) 已存在 → 归属跟随当前用户(同设备重装 / 重登 / 换账号,
  token 归属跟随最后上报者)并刷新 updated_at;不存在 → 插入。APNs 凭证
  未配置也照常收(token 先攒着,凭证到位即生效,无须重装 App);
- DELETE /push-token — App 注销 / 关推送时删除**本人**该 token;不存在 /
  非本人统一 404 反探测(照 subscriptions.py DELETE 风格)。

取舍:不写审计事件(方案内定:低敏操作不新增 event_type,避免牵动审计
计数基线;仅 log,token 隐私只记前 8 位)。发送与失效 token 清理在
app/services/push_apns.py。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.tables import PushDeviceToken
from app.deps import CurrentUser, get_current_user
from app.models import PushTokenIn

log = logging.getLogger(__name__)
router = APIRouter()

# 日志只记 token 前 8 位(隐私;照 wecom webhook URL 打码风格)
_TOKEN_LOG_PREFIX = 8


async def _find_token(
    db: AsyncSession, platform: str, token: str,
) -> PushDeviceToken | None:
    """按唯一约束 (platform, token) 查行(upsert 判据;全局查,不限 user)。"""
    return (await db.execute(
        select(PushDeviceToken).where(
            PushDeviceToken.platform == platform,
            PushDeviceToken.token == token,
        ),
    )).scalar_one_or_none()


# ─── POST:上报 / 续期(幂等 upsert)─────────────────────────────────────────
@router.post("/push-token")
async def register_push_token(
    body: PushTokenIn,
    db: AsyncSession = Depends(get_db),  # noqa: B008  repo 全量同款
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, bool]:
    """上报 device token;重复上报同一 token 返回同样 200(幂等)。"""
    row = await _find_token(db, body.platform, body.token)
    if row is None:
        db.add(PushDeviceToken(
            user_id=user.id, platform=body.platform, token=body.token,
        ))
        try:
            await db.commit()
        except IntegrityError:
            # 并发双端同时上报撞 (platform, token) 唯一约束:回滚后并入更新分支
            await db.rollback()
            row = await _find_token(db, body.platform, body.token)
            if row is None:
                raise
    if row is not None:
        # 已存在:归属跟随最后上报者(同设备换账号登录);其余字段不变,
        # commit 经 TimestampMixin onupdate 刷 updated_at(最后上报时间)
        row.user_id = user.id
        await db.commit()
    log.info(
        "push token registered user=%s platform=%s token=%s…",
        user.id, body.platform, body.token[:_TOKEN_LOG_PREFIX],
    )
    return {"ok": True}


# ─── DELETE:注销(仅本人;404 反探测)────────────────────────────────────────
@router.delete("/push-token", status_code=204)
async def delete_push_token(
    body: PushTokenIn,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> Response:
    """删除本人该 token;不存在 / 非本人统一 404 反探测。"""
    row = (await db.execute(
        select(PushDeviceToken).where(
            PushDeviceToken.platform == body.platform,
            PushDeviceToken.token == body.token,
            PushDeviceToken.user_id == user.id,
        ),
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "push token not found")
    await db.delete(row)
    await db.commit()
    log.info(
        "push token deleted user=%s platform=%s token=%s…",
        user.id, body.platform, body.token[:_TOKEN_LOG_PREFIX],
    )
    return Response(status_code=204)
