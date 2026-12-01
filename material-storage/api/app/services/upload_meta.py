"""上传会话元数据 Redis 键(iOS 后台上传,2026-12-01 方案 §5.1/§7/决策 D5)。

需求:``docs/qdev/2026-12-01-ios-bg-enqueue.md``。create_upload 成功建 multipart
后写 ``upload:meta:{upload_id}``(JSON,TTL 7 天),批量签名端点读它校验
bucket/key 与 create 登记一致(不一致按「会话不存在」409,不泄露登记细节 ——
既有单分片签名无校验是存量缺口,批量端点必须补,否则放大 64 倍),并校验
user_id 归属(P2-9,非本人 403);abort 成功后
删键;complete 侧删除与 status 端点读取(size_bytes 回填 expected_parts)由
对账包负责。键值不落库、纯 Redis,Redis 不可用 ≠ 上传不可用。

降级哲学与 ``routers/assets.py::_upload_redis`` 同款:redis 为 None(无 Redis
部署)全部 no-op / 返回 None;读写失败只 log.warning 不抛 —— 元数据缺失只会让
批量签名端点 409(客户端回退单分片签名旧路径),绝不能拖垮 create/abort 本身。
"""
from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)

# 键模板与 TTL(§7:TTL 7 天,覆盖 iOS 后台全程 + 回前台补完的兜底窗口)
UPLOAD_META_KEY_TEMPLATE = "upload:meta:{upload_id}"
UPLOAD_META_TTL_SECONDS = 7 * 24 * 3600


def upload_meta_key(upload_id: str) -> str:
    return UPLOAD_META_KEY_TEMPLATE.format(upload_id=upload_id)


async def save_upload_meta(
    redis: Any,
    upload_id: str,
    *,
    bucket: str,
    key: str,
    user_id: str,
    size_bytes: int,
) -> None:
    """create_upload 落会话元数据(SET ... EX TTL);失败只 log,不影响 create。

    P2-9:folder_id 死字段已删(全仓 grep 确认无读取方;complete 的 folder
    归属由请求体显式携带并经前缀/bucket 复核,从不读 meta);user_id 是批量
    签名归属校验(同轮 P2-9)的活字段,保留。
    """
    if redis is None:
        return
    try:
        await redis.set(
            upload_meta_key(upload_id),
            json.dumps({
                "bucket": bucket,
                "key": key,
                "user_id": user_id,
                "size_bytes": size_bytes,
            }),
            ex=UPLOAD_META_TTL_SECONDS,
        )
    except Exception as e:
        log.warning("upload meta: 写入失败 upload_id=%s: %s", upload_id, e)


async def get_upload_meta(redis: Any, upload_id: str) -> dict[str, Any] | None:
    """读会话元数据;不存在(未 create / 已过期)/ redis 异常 / JSON 坏行一律
    None —— 调用方(批量签名端点)按「会话不存在」409,方向保守不泄露。"""
    if redis is None:
        return None
    try:
        raw = await redis.get(upload_meta_key(upload_id))
    except Exception as e:
        log.warning("upload meta: 读取失败 upload_id=%s: %s", upload_id, e)
        return None
    if raw is None:
        return None
    try:
        meta = json.loads(raw)
    except ValueError as e:
        log.warning("upload meta: JSON 解析失败 upload_id=%s: %s", upload_id, e)
        return None
    return meta if isinstance(meta, dict) else None


async def delete_upload_meta(redis: Any, upload_id: str) -> None:
    """abort(及 complete,由对账包接入)成功后清键;失败只 log 不抛。"""
    if redis is None:
        return
    try:
        await redis.delete(upload_meta_key(upload_id))
    except Exception as e:
        log.warning("upload meta: 删除失败 upload_id=%s: %s", upload_id, e)
