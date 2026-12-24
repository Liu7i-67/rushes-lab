"""重复文件检测异步 job — 方案 §4.3(docs/qdev/2026-12-24-duplicate-scan-async-job.md)。

职责:把 scan_project_duplicates 的哈希计算从同步 HTTP 搬进 ms-worker 的 arq job
(prod 实证:5,938 候选首扫 ≈30 分钟 @200 文件/分钟,前端 axios 30s 必掐 —— §1;
同步承载是结构性错误,异步作业化根治)。

契约(前后端逐字对齐,不得改名):
  - job 名:run_duplicate_scan_job(WB 侧 routers/projects.py 以
    enqueue_job("run_duplicate_scan_job", project_id=str, is_system_admin=bool,
    actor_user_id=str | None) 入队);
  - 状态键:ms:dup_scan:{job_id}(job_id 取 ctx["job_id"]),value = JSON 字符串,
    TTL 3600s,shape 按 §4.1/§4.3 字面量:
      running: {"state":"running","progress":{"hashed":X,"total":Y}}
      done:    {"state":"done","progress":{…终值…},"result":<DuplicateScanOut 同构 dict>}
      failed:  {"state":"failed","error":"locked | <异常摘要>"}
    前端 2s 轮询;状态端点按 §4.2 读键映射(not_found = 键过期/不存在);
  - 防重入锁:ms:dup_lock:{project_id}(与 routers/projects.py 同 key 空间,scan 侧
    持有者从路由改为本 job;SET NX EX 300 + 随机 token,GET == token 才 DEL,
    每 60s 续期根治「锁 TTL 300s < 首扫时长」的前方案 P2)。

流程(§4.3):抢锁(拿不到写 failed("locked") 后 return)→ 起后台协程每 60s
续期(job 结束 finally 取消)→ 初始写 running → 调 scan_project_duplicates
(progress_cb = 节流回调,每 10 文件或每 2s 至少写一次 progress)→ done 写
serialize_scan_result 结果 → 其它异常写 failed(异常摘要)→ finally 取消续期 +
释放锁。

惯例对齐 workers/batch_download.py / baidu_backup.py 先例:job 自建 DB
session(get_sessionmaker,async with 收尾)与 PresignService(get_settings())
(worker 不跑 api lifespan,依赖自建);redis 一律 ctx["redis"];同步阻塞段由
scan 服务内部 asyncio.to_thread 承担,本 job 不碰 boto3;worker 不用 permissions
(scan 服务本就不需要,§4.3)。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import Any

from app.db.session import get_sessionmaker
from app.services.duplicate_cleanup import scan_project_duplicates
from app.services.duplicate_models import serialize_scan_result
from app.services.presign import PresignService
from app.settings import get_settings

log = logging.getLogger("worker.dup_scan")

# ─── 契约常量(§4.1/§4.3;键名与 TTL 不得偏离文档)─────────────────────────────
DUP_LOCK_TTL_SECONDS = 300        # 锁 TTL(SET NX EX 300,与路由侧 _DUP_LOCK_TTL_SECONDS 同值)
SCAN_STATUS_TTL_SECONDS = 3600    # 状态键 ms:dup_scan:{job_id} TTL(前端轮询回放窗)
_LOCK_RENEW_INTERVAL_S = 60       # 续期周期(§4.3 第 2 步)
_PROGRESS_EVERY_N_FILES = 10      # progress 节流:每 10 个文件写一次
_PROGRESS_MIN_INTERVAL_S = 2.0    # 或每 2s 至少一次
_ERROR_SUMMARY_MAX_CHARS = 200    # failed error 摘要截断(对齐 thumbnail str(e)[:200] 先例)


def _dup_lock_key(project_id: str) -> str:
    """防重入锁键(与 routers/projects.py _dup_lock_key 同一 key 空间,scan/clean 互斥)。"""
    return f"ms:dup_lock:{project_id}"


def _scan_status_key(job_id: str) -> str:
    """状态键(§4.1):value = JSON 字符串,TTL 3600,前端轮询读。"""
    return f"ms:dup_scan:{job_id}"


async def _write_status(redis: Any, key: str, payload: dict[str, Any]) -> None:
    """写状态键(一律 set(key, json.dumps(...), ex=3600));Redis 故障只 log 不炸
    扫描(降级口径对齐路由侧「redis 异常不阻断业务」)。"""
    try:
        await redis.set(key, json.dumps(payload), ex=SCAN_STATUS_TTL_SECONDS)
    except Exception as e:
        log.warning("dup scan status write fail key=%s err=%s", key, e)


async def _renew_lock_loop(redis: Any, project_id: str, token: str) -> None:
    """每 60s 续期锁 TTL(§4.3 第 2 步):值仍为本 token 才续(SET EX 300 重置
    TTL),防给后来者续命;Redis 故障只 log,下个周期自然重试。

    ⚠ token 比较必须 bytes 对 bytes:arq 的 ctx["redis"](ArqRedis)底层连接池
    不支持 decode_responses(arq connections.py 构造 pool 无该参数)→ redis-py
    默认不解码 → GET 恒返回 bytes。路由侧同款 str == 能用是因为 app/main.py
    显式 decode_responses=True,worker pool 与之不同;用 str == 恒 False =
    续期永不生效,锁 TTL 钉死 300s,而首扫 ≈30min —— >300s 后互斥归零。
    """
    key = _dup_lock_key(project_id)
    token_bytes = token.encode()
    while True:
        await asyncio.sleep(_LOCK_RENEW_INTERVAL_S)
        try:
            if await redis.get(key) == token_bytes:
                await redis.set(key, token, ex=DUP_LOCK_TTL_SECONDS)
        except Exception as e:
            log.warning("dup scan lock renew fail project=%s err=%s", project_id, e)


async def _release_dup_lock(redis: Any, project_id: str, token: str) -> None:
    """GET == token 才 DEL(防误删后来者锁;TTL 兜底进程崩溃残留键,同路由侧口径)。

    ⚠ token 比较用 bytes(arq pool 不做 decode_responses,GET 恒 bytes,根因见
    _renew_lock_loop 注)—— str == 恒 False 会让锁永不 DEL,短扫描后残留
    ≤300s 幽灵锁,用户重试全吃 409。
    """
    try:
        key = _dup_lock_key(project_id)
        if await redis.get(key) == token.encode():
            await redis.delete(key)
    except Exception as e:
        log.warning("dup scan lock release fail project=%s err=%s", project_id, e)


async def run_duplicate_scan_job(
    ctx: dict[str, Any],
    *,
    project_id: str,
    is_system_admin: bool,
    actor_user_id: str | None = None,
) -> None:
    """重复文件检测 job(§4.3;job 名/kwargs 与 WB 路由 enqueue 逐字对齐)。

    actor_user_id 仅保留入参对齐 WB 入队契约(扫描链路无审计写,clean 才有);
    scan 服务自按 is_system_admin 决定 sensitive 目录排除。无返回值:终态一律
    落 Redis 状态键,前端轮询为准(arq keep_result 与本链路无关)。
    """
    redis = ctx["redis"]
    job_id = str(ctx.get("job_id") or "")
    status_key = _scan_status_key(job_id)
    token = uuid.uuid4().hex
    pid_uuid = uuid.UUID(project_id)  # 契约上 WB 传 str(project.id);坏值 job 直接报错

    # 1) 抢锁(SET NX EX 300 + 随机 token;Redis 故障降级放行,同路由侧口径)
    try:
        acquired = await redis.set(
            _dup_lock_key(project_id), token, nx=True, ex=DUP_LOCK_TTL_SECONDS,
        )
    except Exception as e:
        log.warning("dup scan lock acquire fail (degrade=proceed) project=%s err=%s",
                    project_id, e)
        acquired = True
    if not acquired:
        # 他人持锁(sync clean 在跑/另一个 scan 在跑):前端复用既有 409 文案分支
        log.info("dup scan locked, mark failed project=%s job=%s", project_id, job_id)
        await _write_status(redis, status_key, {"state": "failed", "error": "locked"})
        return

    # 2) 后台续期协程(job 结束 finally 取消)
    renew_task = asyncio.create_task(_renew_lock_loop(redis, project_id, token))

    # progress 节流(§4.3 第 4 步,简单计数 + 时间戳):首回调必写(total 变化),
    # 其后每 10 个文件或每 2s 至少落一次 Redis;写为 fire-and-forget task,
    # 引用集防 GC(RUF006),done 前统一 gather 收敛保证不与终态写乱序
    progress_tasks: set[asyncio.Task[None]] = set()
    state: dict[str, Any] = {"hashed": 0, "total": 0, "ts": time.monotonic()}

    def _flush_progress(hashed: int, total: int) -> None:
        task = asyncio.create_task(_write_status(redis, status_key, {
            "state": "running",
            "progress": {"hashed": hashed, "total": total},
        }))
        progress_tasks.add(task)

        def _done(t: asyncio.Task[None]) -> None:
            progress_tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                log.warning("dup scan progress write fail job=%s err=%s", job_id, t.exception())

        task.add_done_callback(_done)

    def progress_cb(hashed: int, total: int) -> None:
        """service 阶段 2 逐文件回写 commit 后触发;节流后写 Redis(异常由
        service _emit_progress 吞掉,不炸扫描)。"""
        now = time.monotonic()
        if (
            total != state["total"]
            or hashed - int(state["hashed"]) >= _PROGRESS_EVERY_N_FILES
            or now - float(state["ts"]) >= _PROGRESS_MIN_INTERVAL_S
        ):
            state.update(hashed=hashed, total=total, ts=now)
            _flush_progress(hashed, total)

    try:
        # 3) 初始 running(§4.3 第 3 步字面量)
        await _write_status(redis, status_key, {
            "state": "running", "progress": {"hashed": 0, "total": 0},
        })

        # 4) 扫描(session/presign 自建,async with 收尾;对齐 baidu_backup 先例)
        sm = get_sessionmaker()
        presign = PresignService(get_settings())
        async with sm() as db:
            result = await scan_project_duplicates(
                db, presign, pid_uuid,
                is_system_admin=is_system_admin, progress_cb=progress_cb,
            )

        # 等在途 progress 写收敛,保证 done 后写不被乱序的 running 覆盖
        if progress_tasks:
            await asyncio.gather(*list(progress_tasks), return_exceptions=True)

        # 5) done(终值 progress + serialize_scan_result 结果,§4.3 第 5 步):
        #    hashed 用权威值 result.hashed_now_count(state 节流值最多落后 9 文件);
        #    total 仍取 state(= 本次需算哈希的文件数,与 running 语义一致)
        await _write_status(redis, status_key, {
            "state": "done",
            "progress": {
                "hashed": result.hashed_now_count,
                "total": int(state["total"]),
            },
            "result": serialize_scan_result(result),
        })
        log.info(
            "dup scan done project=%s job=%s candidates=%d hashed_now=%d groups=%d failed=%d",
            project_id, job_id, result.candidate_files, result.hashed_now_count,
            result.duplicate_group_count, len(result.failed_assets),
        )
    except Exception as e:
        # 5b) 其它异常写 failed(error = 异常摘要;locked 已在抢锁分支单独写)。
        # 先收敛在途 progress 写(与 done 路径同款),防乱序 running 覆盖 failed 终态
        log.exception("dup scan failed project=%s job=%s err=%s", project_id, job_id, e)
        if progress_tasks:
            await asyncio.gather(*list(progress_tasks), return_exceptions=True)
        await _write_status(redis, status_key, {
            "state": "failed",
            "error": f"{type(e).__name__}: {e}"[:_ERROR_SUMMARY_MAX_CHARS],
        })
    finally:
        # 6) 取消续期 + 释放锁(GET==token 才 DEL;CancelledError 属 BaseException,
        #    不进上方 except,arq timeout 取消也走这里,状态键由 TTL 自然过期)
        renew_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renew_task
        await _release_dup_lock(redis, project_id, token)
        if progress_tasks:
            await asyncio.gather(*list(progress_tasks), return_exceptions=True)
