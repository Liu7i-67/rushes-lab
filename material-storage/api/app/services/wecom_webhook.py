"""企业微信群机器人 webhook 推送 — text 消息(订阅上传提醒,2026-12-03)。

需求:`docs/qdev/2026-12-03-project-subscription-notify.md`(F11 / D9)。

协议:POST JSON ``{"msgtype":"text","text":{"content":content}}`` 到
``https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<UUID>``,
响应 ``{"errcode":0,"errmsg":"ok"}`` = 成功。webhook URL 由 router 层强校验
官方域名 + UUID key(D4:锁死 qyapi.weixin.qq.com,堵 SSRF 注入面),本模块
不做 URL 校验、拿到什么发什么。

纯 text 类型(D9:markdown 转义坑多,text 最稳);无 upload_media 两步流程
(那是图片/文件消息才需要,参照 App 侧 app/lib/services/wecom_push.dart 注释)。

**绝不 raise**(F11:单个订阅者的企微失败只 log,不影响其他订阅者 /
调用方主流程)——任何异常(网络 / 超时 / 非 200 / 非 JSON / errcode≠0)
一律返回 False。瞬时网络异常(ConnectTimeout / ReadTimeout / ConnectError)
额外重试一次(2026-12-04:生产排查为一次性瞬时超时整条丢提醒,且 httpx
超时异常 ``str()`` 为空、日志不可诊断 → 失败日志补记异常类型名);业务性
失败(HTTP 非 200 / 非 JSON / errcode≠0)不重试,重发无意义。
"""
from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

# 5s 超时(需求 F11 硬项;群机器人正常应答在百毫秒级),每次尝试独立计时
_TIMEOUT_SECONDS = 5.0

# 瞬时网络异常白名单 → sleep 后重试一次(共最多 2 次尝试)。「部分成功」取舍:
# 若第一次请求其实已送达企微、只是响应阶段 ReadTimeout,重发会在群里出现重复
# 消息 —— best-effort 提醒场景下可接受(宁可偶尔重复,不可整条静默丢失)。
_TRANSIENT_EXCEPTIONS = (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError)

_MAX_ATTEMPTS = 2
_RETRY_DELAY_SECONDS = 0.5


async def send_wecom_text(webhook_url: str, content: str) -> bool:
    """POST text 消息到群机器人;``errcode == 0`` → True,其余一律 False(不抛)。

    瞬时网络异常 sleep 0.5s 后重试一次(共最多 2 次尝试,每次 timeout 5s);
    业务性失败(HTTP 非 200 / 非 JSON / errcode≠0)不重试(重发无意义)。
    """
    payload = {"msgtype": "text", "text": {"content": content}}
    url_for_log = f"{webhook_url[:60]}..."  # 沿用打码风格:只取前 60 字符
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            for attempt in range(1, _MAX_ATTEMPTS + 1):
                try:
                    resp = await client.post(webhook_url, json=payload)
                except _TRANSIENT_EXCEPTIONS as e:
                    if attempt >= _MAX_ATTEMPTS:
                        log.warning(
                            "wecom webhook post fail url=%s: %s: %s",
                            url_for_log, type(e).__name__, e,
                        )
                        return False
                    log.debug(
                        "wecom webhook transient %s (attempt %d/%d), retry in %.1fs url=%s",
                        type(e).__name__, attempt, _MAX_ATTEMPTS, _RETRY_DELAY_SECONDS, url_for_log,
                    )
                    await asyncio.sleep(_RETRY_DELAY_SECONDS)
                    continue
                except Exception as e:
                    log.warning("wecom webhook post fail url=%s: %s: %s", url_for_log, type(e).__name__, e)
                    return False
                # —— 已拿到响应:以下业务性失败一律不重试(重发无意义)——
                if resp.status_code != 200:
                    log.warning("wecom webhook http %s body=%s", resp.status_code, resp.text[:200])
                    return False
                try:
                    data = resp.json()
                except Exception:
                    log.warning("wecom webhook non-json body=%s", resp.text[:200])
                    return False
                errcode = data.get("errcode")
                if errcode != 0:
                    log.warning(
                        "wecom webhook errcode=%s errmsg=%s url=%s",
                        errcode, data.get("errmsg"), url_for_log,
                    )
                    return False
                return True
    except Exception as e:  # AsyncClient 构造等意外异常兜底:绝不 raise(F11)
        log.warning("wecom webhook post fail url=%s: %s: %s", url_for_log, type(e).__name__, e)
        return False
    return False  # 理论不可达(循环内每条路径都 return),类型检查保底
