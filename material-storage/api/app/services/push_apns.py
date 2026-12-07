"""iOS APNs 直连推送 — best-effort(2026-12-04)。

职责:
- ``send_to_user`` — 查 push_device_tokens(user_id + platform='ios'),逐 token
  发 NotificationRequest(aps alert + sound + thread-id + badge,custom 带
  kind/link);返回成功条数;全函数 try/except 包裹**绝不 raise**(失败仅
  log,不影响调用方落库 / 主流程,对齐 wecom_webhook 的 best-effort 语义)。
- 失效 token 清理:APNs 对已卸载 / 注销的 token 返回 410 Gone +
  reason=Unregistered(aioapns 无专用异常,只有结果码)→ 删该行,避免
  每次通知都对着死 token 白发;sandbox / production token 不同,混存无碍。

设计:
- **进程级懒单例** ``_get_apns_client``:CLAUDE.md 硬约束「外部依赖不在
  module 顶层建 client」,而 worker(arq)进程没有 FastAPI app / app.state
  可挂 → 仿 ``get_settings()`` 懒单例,API 与 worker 进程各自持有、互不可见;
  构造/建连都有开销,复用同一 client 走 HTTP/2 长连接多路复用。
- 调用方都在后台路径(FastAPI BackgroundTask / worker 内联),逐 token
  await 数百 ms 可接受;不在请求热路径直发。
- 未配置(四项凭证缺一)→ no-op:send_to_user 直接返回 0,不构造 client
  (零报错语义,对齐 smtp / aliyun_sms 的开关模式)。
- .p8 私钥走 env 单行 base64(APNS_KEY_P8_B64;密钥只进 .env 不进 git),
  解码后的 PEM **内容**直接传 aioapns ``key=``(PyJWT 2.x ECAlgorithm 按
  内容加载密钥、不收文件路径,无须 tempfile 落盘)。
"""
from __future__ import annotations

import base64
import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Notification, PushDeviceToken
from app.settings import Settings, get_settings

if TYPE_CHECKING:  # aioapns 只做注解;运行时严禁顶层 import(见下「懒 import」)
    from aioapns import APNs, NotificationRequest

log = logging.getLogger(__name__)

# body 截断(APNs payload 上限 4KB,标题 + 自定义字段之外留足余量)
_MAX_BODY_CHARS = 300

# token 隐私:日志只记前 8 位(照 webhook 打码风格)
_TOKEN_LOG_PREFIX = 8

# 进程级懒单例(API / worker 各自持有;仿 settings._settings 写法)
_apns_client: APNs | None = None


def _get_apns_client(settings: Settings) -> APNs:
    """首次用时从 settings 构造 APNs client,之后复用(懒单例)。

    **aioapns 必须 lazy import**(2026-12-04 dev 部署实证的钉子):本模块被
    notifications → routers 顶层传递 import,若在模块顶层 import aioapns,
    则「代码先行、pip 滞后」的部署(bind mount rsync + restart,镜像重建前)
    会让 api/worker 直接 ModuleNotFoundError crash-loop,连「未配置=no-op」
    都进不去。运行时 import 收敛在本函数与 ``_build_request``——仅当四项
    凭证齐备真正要发时才需要包存在。

    前置:调用方已按 ``settings.apns_enabled`` 判过四项凭证齐备
    (b64 解码 / APNs() 构造异常由 send_to_user 的兜底 try 接住,不外抛)。
    """
    global _apns_client
    if _apns_client is None:
        from aioapns import APNs  # 懒 import,钉子见 docstring

        key = base64.b64decode(settings.apns_key_p8_b64 or "").decode("utf-8")
        _apns_client = APNs(
            key=key,
            key_id=settings.apns_key_id,
            team_id=settings.apns_team_id,
            topic=settings.apns_bundle_id,
            use_sandbox=settings.apns_use_sandbox,
        )
        log.info(
            "apns client created sandbox=%s team=%s bundle=%s",
            settings.apns_use_sandbox, settings.apns_team_id, settings.apns_bundle_id,
        )
    return _apns_client


def _build_request(
    token: str, *, kind: str, title: str, body: str | None, link: str | None,
    badge: int | None = None,
) -> NotificationRequest:
    """拼 aps payload(alert / sound / thread-id / badge)+ custom(kind, link)。

    badge 未传时不写该键(缺省语义下 iOS 维持当前角标不变,兼容旧调用方);
    传入时负数 clamp 到 0。body 截断到 300 字符防超 payload;thread-id = kind
    让同业务通知在通知中心折叠。push_type 显式 alert(2026-12-04 hardening):
    aioapns 4.0 缺省不发 ``apns-push-type`` HTTP/2 header,Apple iOS 13+ 规范
    要求按内容传 alert,缺省可能被系统延迟或丢弃。
    """
    aps: dict[str, Any] = {
        "alert": {"title": title, "body": (body or "")[:_MAX_BODY_CHARS]},
        "sound": "default",
        "thread-id": kind,
    }
    if badge is not None:
        aps["badge"] = max(0, badge)
    message: dict[str, Any] = {"aps": aps, "kind": kind}
    if link:
        message["link"] = link
    from aioapns import NotificationRequest, PushType  # 懒 import,钉子见 _get_apns_client

    return NotificationRequest(
        device_token=token,
        message=message,
        push_type=PushType.ALERT,
    )


async def _count_unread(db: AsyncSession, user_id: uuid.UUID) -> int | None:
    """查当前用户未读通知数作为 aps.badge;查询异常仅记日志返回 None(不拦推送)。

    口径与 routers/notifications.py 的 unread_count 严格一致
    (user_id 匹配 + read_at IS NULL;user_id 已有索引,零迁移)。
    """
    try:
        res = await db.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None)),
        )
        return int(res.scalar_one())
    except Exception as e:
        log.warning(
            "apns unread count fail user=%s: %s: %s",
            user_id, type(e).__name__, e,
        )
        # 防异常后 session 停在 pending-rollback 态,污染调用方后续同 session
        # 操作(如邮件路径的 db.get);rollback 自身失败也只记日志,保持 best-effort。
        try:
            await db.rollback()
        except Exception as re_exc:
            log.warning(
                "apns unread rollback fail user=%s: %s: %s",
                user_id, type(re_exc).__name__, re_exc,
            )
        return None


def _is_unregistered(result: Any) -> bool:
    """410 Gone / reason=Unregistered → token 已失效(aioapns 只有结果码)。"""
    return result.status == "410" or (result.description or "") == "Unregistered"


async def send_to_user(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    badge: int | None = None,
) -> int:
    """给 user 全部 iOS 设备发一条系统推送,返回成功条数。**绝不 raise**。

    - 未配置 APNs → no-op 返回 0(设备 token 照常可上报,凭证到位即生效);
    - 单个 token 失败不影响其他 token;410/Unregistered 顺手删行;
    - badge 未显式传入时查未读数补 aps.badge(查失败降级不传,不拦推送);
      解析放在「无 token 短路」之后,无 iOS 设备不产生多余 DB 查询;
    - 失败日志必须带异常类型名(wecom 教训:超时异常 ``str()`` 为空,
      ``type(e).__name__`` 才可诊断)。
    """
    try:
        settings = get_settings()
        if not settings.apns_enabled:
            return 0  # 未配置 = 全链路 no-op
        client = _get_apns_client(settings)
        res = await db.execute(
            select(PushDeviceToken).where(
                PushDeviceToken.user_id == user_id,
                PushDeviceToken.platform == "ios",
            ),
        )
        tokens = list(res.scalars().all())
        if not tokens:
            return 0

        # badge 解析:显式传入直接用;否则查未读数(best-effort,None = 不写该键)
        resolved_badge = badge if badge is not None else await _count_unread(db, user_id)

        sent = 0
        gone: list[PushDeviceToken] = []
        for row in tokens:
            token_log = row.token[:_TOKEN_LOG_PREFIX]
            try:
                request = _build_request(
                    row.token, kind=kind, title=title, body=body, link=link,
                    badge=resolved_badge,
                )
                result = await client.send_notification(request)
            except Exception as e:
                log.warning(
                    "apns send fail user=%s kind=%s token=%s…: %s: %s",
                    user_id, kind, token_log, type(e).__name__, e,
                )
                continue
            if result.is_successful:
                sent += 1
            elif _is_unregistered(result):
                log.info(
                    "apns token unregistered user=%s token=%s… (status=%s) — removing",
                    user_id, token_log, result.status,
                )
                gone.append(row)
            else:
                log.warning(
                    "apns send rejected user=%s kind=%s token=%s…: status=%s reason=%s",
                    user_id, kind, token_log, result.status, result.description,
                )

        if gone:
            try:
                for row in gone:
                    await db.delete(row)
                await db.commit()
            except Exception:
                log.exception(
                    "apns dead-token cleanup fail user=%s count=%d", user_id, len(gone),
                )
        # 成功路径也记一笔(2026-12-04 TestFlight 排查实证:成功静默导致
        # 「发了没收到」无法区分「没发」「发了设备没展示」;失败已有 warning)
        log.info(
            "apns fanout user=%s kind=%s badge=%s sent=%d/%d",
            user_id, kind, resolved_badge, sent, len(tokens),
        )
        return sent
    except Exception:
        log.exception("push_apns send_to_user fail user=%s kind=%s", user_id, kind)
        return 0
