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
一律返回 False。
"""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

# 5s 超时(需求 F11 硬项;群机器人正常应答在百毫秒级)
_TIMEOUT_SECONDS = 5.0


async def send_wecom_text(webhook_url: str, content: str) -> bool:
    """POST text 消息到群机器人;``errcode == 0`` → True,其余一律 False(不抛)。"""
    payload = {"msgtype": "text", "text": {"content": content}}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.post(webhook_url, json=payload)
    except Exception as e:
        log.warning("wecom webhook post fail url=%s...: %s", webhook_url[:60], e)
        return False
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
            "wecom webhook errcode=%s errmsg=%s url=%s...",
            errcode, data.get("errmsg"), webhook_url[:60],
        )
        return False
    return True
