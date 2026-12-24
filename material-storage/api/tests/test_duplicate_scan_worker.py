"""重复文件检测 worker 锁续期/释放的 bytes 契约回归锚(docs/qdev/2026-12-24-duplicate-scan-async-job.md §4.3)。

背景(P0 回归锚,后端域专职测试发现):arq 的 ctx["redis"] 复用 redis-py 连接但**不做
decode_responses**,GET 返回恒为 bytes;锁值以 str token 写入,读回即 token.encode()。
回归红线:worker 侧一切「GET == token」比较必须对 bytes 生效(与 token.encode() 比较、
先 decode 再比、或双边 b"" 字面量,实现写法不限 —— 本文件只钉**行为**,不钉写法)。
本文件以修复后语义为目标编写:GET 返回 bytes 时 release/renew 必须正确工作;WA 的
bytes 比较修复落地前跑本文件应当红,落地后转绿,即验收锚。

锁键 TTL 语义(§4.1/§4.3,与 routers/projects.py 同一 key 空间):
  - 键:ms:dup_lock:{project_id};抢锁 SET NX EX 300 + 随机 token;
  - 续期:_renew_lock_loop 每 _LOCK_RENEW_INTERVAL_S(契约 60s)一轮,值仍为本 token 才
    SET(key, token, ex=300) 重置 TTL;值比对失败不 SET(防给后来者续命);Redis 故障只
    log,下个周期自然重试;
  - 释放:_release_dup_lock GET == token 才 DEL(防误删后来者锁);TTL 兜底进程崩溃残留键。

Fake 设计(模拟 arq 不解码语义 —— 本文件关键):set 原样存值并记录调用参数;get 对 str
存值返回 .encode()(GET 恒 bytes),不存在返回 None;delete(*keys) 即删并记录。不连真
Redis,仅测锁治理协程本身。

范围约束:只 import app.workers.duplicate_scan 本模块,不 import app.workers.main(会拖
job 注册链);_renew_lock_loop 每轮读模块属性 _LOCK_RENEW_INTERVAL_S,故用 namespace
import 以便 monkeypatch 模块属性加速周期(仓内先例 test_batch_download_link.py 直调 worker)。
"""
from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest

import app.workers.duplicate_scan as dup_scan_worker

_PROJECT_ID = "5dc6a713-08d9-4c94-9334-089b0720828b"  # 异步方案 §1 prod 实证案例同款
_LOCK_KEY = f"ms:dup_lock:{_PROJECT_ID}"  # §4.1 契约键格式,逐字钉死
_TOKEN_OURS = "tok-ours-0123456789abcdef"
_TOKEN_OTHER = "tok-other-fedcba9876543210"
_RENEW_TEST_INTERVAL_S = 0.05  # monkeypatch 后的续期周期(原契约 60s)


class _ArqRedisFake:
    """最小 fake redis:模拟 arq ctx["redis"] 的**不解码**语义(GET 恒 bytes)。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.set_calls: list[dict[str, Any]] = []
        self.delete_calls: list[str] = []

    async def set(self, key: str, value: Any, ex: int | None = None, **kwargs: Any) -> str | None:
        """set(key, value, ex=..., nx=...):记录调用参数;nx 且键已存在时不覆盖。"""
        self.set_calls.append({"key": key, "value": value, "ex": ex, "kwargs": kwargs})
        if kwargs.get("nx") and key in self.store:
            return None  # redis-py NX 失败返回 None
        self.store[key] = value
        return "OK"

    async def get(self, key: str) -> bytes | None:
        """arq 语义回归锚:str 存值读回恒为 .encode();键不存在返回 None。"""
        value = self.store.get(key)
        return None if value is None else value.encode()

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self.delete_calls.append(key)
            self.store.pop(key, None)


async def test_release_dup_lock_deletes_when_get_returns_our_token_bytes() -> None:
    """锁值为本 token(str 写入 -> GET 恒 bytes)-> 比对通过 -> DEL 发生、键消失。"""
    fake = _ArqRedisFake()
    await fake.set(_LOCK_KEY, _TOKEN_OURS, ex=dup_scan_worker.DUP_LOCK_TTL_SECONDS)
    # fake 语义自检:str 存值读回必为 bytes(P0 场景的前置事实)
    assert await fake.get(_LOCK_KEY) == _TOKEN_OURS.encode()

    await dup_scan_worker._release_dup_lock(fake, _PROJECT_ID, _TOKEN_OURS)

    assert await fake.get(_LOCK_KEY) is None  # DEL 发生(回归锚:bytes 比较必须通过)
    assert _LOCK_KEY in fake.delete_calls


async def test_release_dup_lock_keeps_lock_when_other_token_holds_it() -> None:
    """锁值是别的 token(GET 回 bytes)-> 比对失败 -> 不 DEL(防误删他人锁)。"""
    fake = _ArqRedisFake()
    await fake.set(_LOCK_KEY, _TOKEN_OTHER, ex=dup_scan_worker.DUP_LOCK_TTL_SECONDS)

    await dup_scan_worker._release_dup_lock(fake, _PROJECT_ID, _TOKEN_OURS)

    assert await fake.get(_LOCK_KEY) == _TOKEN_OTHER.encode()  # 他人锁原样健在
    assert fake.delete_calls == []


async def test_release_dup_lock_missing_key_is_noop() -> None:
    """键不存在(TTL 过期/已释放)-> no-op 不抛异常。"""
    fake = _ArqRedisFake()
    await dup_scan_worker._release_dup_lock(fake, _PROJECT_ID, _TOKEN_OURS)
    assert fake.delete_calls == []


async def test_renew_lock_loop_resets_ttl_while_token_is_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """持锁期间每周期 SET(key, token, ex=300) 续期,锁值不被换走。

    monkeypatch 模块属性 _LOCK_RENEW_INTERVAL_S=0.05 加速周期(测试完自动还原);
    循环先 sleep 后比对,跑 ~0.2s 应发生 >=1 次续期。
    """
    fake = _ArqRedisFake()
    await fake.set(_LOCK_KEY, _TOKEN_OURS, ex=dup_scan_worker.DUP_LOCK_TTL_SECONDS)
    fake.set_calls.clear()  # 只统计续期循环发出的 SET

    monkeypatch.setattr(dup_scan_worker, "_LOCK_RENEW_INTERVAL_S", _RENEW_TEST_INTERVAL_S)
    task = asyncio.create_task(dup_scan_worker._renew_lock_loop(fake, _PROJECT_ID, _TOKEN_OURS))
    await asyncio.sleep(0.2)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

    renews = [
        call for call in fake.set_calls
        if call["key"] == _LOCK_KEY and call["ex"] == dup_scan_worker.DUP_LOCK_TTL_SECONDS
    ]
    assert renews, "0.2s 内(周期 0.05s)应发生至少 1 次续期 SET"
    assert all(call["value"] == _TOKEN_OURS for call in renews)
    assert await fake.get(_LOCK_KEY) == _TOKEN_OURS.encode()  # 锁值仍是本 token(GET 恒 bytes)


async def test_renew_lock_loop_skips_set_after_lock_takeover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """锁值被他人覆盖 -> GET 比对失败 -> 不 SET(防给后来者续命),他人锁值原样未动。"""
    fake = _ArqRedisFake()
    await fake.set(_LOCK_KEY, _TOKEN_OTHER, ex=dup_scan_worker.DUP_LOCK_TTL_SECONDS)
    fake.set_calls.clear()

    monkeypatch.setattr(dup_scan_worker, "_LOCK_RENEW_INTERVAL_S", _RENEW_TEST_INTERVAL_S)
    task = asyncio.create_task(dup_scan_worker._renew_lock_loop(fake, _PROJECT_ID, _TOKEN_OURS))
    await asyncio.sleep(0.15)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

    assert fake.set_calls == []
    assert await fake.get(_LOCK_KEY) == _TOKEN_OTHER.encode()


def test_lock_constants_contract() -> None:
    """TTL/周期契约钉死(§4.1/§4.3):锁 TTL 300、续期周期 60s、状态键 TTL 3600。"""
    assert dup_scan_worker.DUP_LOCK_TTL_SECONDS == 300
    assert dup_scan_worker._LOCK_RENEW_INTERVAL_S == 60
    assert dup_scan_worker.SCAN_STATUS_TTL_SECONDS == 3600
