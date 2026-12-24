"""项目重复文件检测与清理核心服务 — 方案 §5.5(docs/qdev/2026-12-24-project-duplicate-cleanup.md)。

结构:纯函数(compute_stream_sha256 / merge_user_labels)→
scan_project_duplicates(SQL size 预过滤 → 按需懒计算 SHA-256 逐个回写 content_hash
缓存 → 按 content_hash 分组排序)与 clean_project_duplicates(逐组严格重校验 →
先合并 user_labels 再逐个 purge_active_asset 物理删除 → 汇总审计)。
结果/入落数据类拆在 duplicate_models.py(≤500 行约束,同仓 archive_download_dto 先例)。

红线:不改 asset_purge.py 内部契约 —— purge_active_asset 全 keyword-only 原样
直呼,audit_details 覆盖默认 source(同文件 150-152 行的 details.update 口径);
同步 boto3 一律 asyncio.to_thread(Semaphore(4) 限并发,逐个完成即 commit,
中途断开不丢已算缓存);StreamingBody finally close 防连接泄漏。

敏感目录红线(§3.2):非系统 admin 的扫描 SQL 直接排除 folder.is_sensitive = true
(统计数字与明细一并排除,零泄露;sensitive folder 限直挂 project 一级,
folders.py:146-147,故无「非敏感子夹挂在敏感夹下」的嵌套泄漏面);清理阶段对
keep / remove 逐项重校验 is_sensitive,任一项命中即整组跳过。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Asset, Folder
from app.services.asset_purge import PurgeIncompleteError, purge_active_asset
from app.services.audit import AuditService
from app.services.duplicate_models import (
    DuplicateAssetItem,
    DuplicateCleanGroupIn,
    DuplicateCleanResult,
    DuplicateFailedItem,
    DuplicateGroup,
    DuplicateScanResult,
)
from app.services.permissions import PermissionsService
from app.services.presign import PresignService

log = logging.getLogger(__name__)

# 流式哈希:1MB 分块(SHA-256 计算粒度,非上传分片);并发 4(§5.5,防 HDD I/O 打满)
HASH_CHUNK_SIZE = 1024 * 1024
HASH_CONCURRENCY = 4
# user_labels 列约束 ARRAY(String(64)):超 64 字符标签跳过(不截断,防产生伪标签)
LABEL_MAX_CHARS = 64


# ─── 纯函数 ───────────────────────────────────────────────────────────────────


def compute_stream_sha256(
    presign: PresignService, bucket: str, key: str, chunk_size: int = HASH_CHUNK_SIZE,
) -> str:
    """同步流式 SHA-256(调用方 asyncio.to_thread 调度):get_object_streaming →
    iter_chunks 喂 hashlib,返回 64 位小写 hex;finally close 防 StreamingBody 泄漏。"""
    body = presign.get_object_streaming(bucket, key)
    try:
        digest = hashlib.sha256()
        for chunk in body.iter_chunks(chunk_size):
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        body.close()


def merge_user_labels(base_labels: list[str], extra_lists: list[list[str]]) -> list[str]:
    """把待删重复文件的 user_labels 去重合并到保留文件(§5.5 纯函数契约)。

    base_labels 原顺序原样保留(不做额外去重清洗);按顺序遍历 extra_lists 的每个
    标签:strip() 后为空跳过;strip() 后长度 > 64 跳过(不截断);已出现过跳过。
    """
    merged = list(base_labels)
    seen = set(merged)
    for extra in extra_lists:
        for raw in extra:
            label = raw.strip()
            if not label or len(label) > LABEL_MAX_CHARS or label in seen:
                continue
            seen.add(label)
            merged.append(label)
    return merged


# ─── 扫描内部辅助 ─────────────────────────────────────────────────────────────


@dataclass(slots=True)
class _Candidate:
    """扫描期内部行(字段快照,哈希回写 commit 后不再触碰 ORM 实例,规避过期读)。"""

    item: DuplicateAssetItem
    minio_bucket: str
    minio_key: str
    content_hash: str | None


def _folder_path_for(
    folder_map: dict[uuid.UUID, tuple[uuid.UUID | None, str]],
    folder_id: uuid.UUID,
    filename: str,
) -> str:
    """「父链目录名/文件名」展示路径(folders.py 搜索 path_names 同向:根 → 叶);
    seen 集合防环(同 folders.py:763 双保险);链空 → 文件名本身。"""
    names: list[str] = []
    cur: uuid.UUID | None = folder_id
    seen: set[uuid.UUID] = set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        entry = folder_map.get(cur)
        if entry is None:
            break
        parent_id, name = entry
        names.append(name)
        cur = parent_id
    names.reverse()
    return "/".join([*names, filename])


# ─── 扫描 ─────────────────────────────────────────────────────────────────────


def _emit_progress(
    progress_cb: Callable[[int, int], None] | None, hashed: int, total: int,
) -> None:
    """progress 回调防炸封装(duplicate-scan-async 方案 §4.4):callback 异常只
    log.warning,绝不中断扫描本身;cb 为 None 时零开销直通(既有同步路径零变化)。"""
    if progress_cb is None:
        return
    try:
        progress_cb(hashed, total)
    except Exception as e:
        log.warning("dup scan progress_cb error: %s", e)


async def scan_project_duplicates(
    db: AsyncSession,
    presign: PresignService,
    project_id: uuid.UUID,
    *,
    is_system_admin: bool,
    progress_cb: Callable[[int, int], None] | None = None,
) -> DuplicateScanResult:
    """三阶段扫描:SQL size 预过滤 → 候选懒计算 SHA-256 逐个回写缓存 → 分组排序。

    权限守门在路由层;本函数只按 is_system_admin 决定是否排除 sensitive 目录
    (§3.2 红线:非 admin 的统计数字与明细一并排除)。permissions 不入参:
    扫描路径无 FGA 调用(与 clean 不同,后者逐项重校验需 permissions purge)。

    progress_cb(duplicate-scan-async 方案 §4.4,keyword-only 默认 None,向后兼容):
    阶段 2 开始前回调 (0, total)(total = 本次需要算哈希的文件数,即已缓存命中
    之外的 to_hash 长度);每成功算完并回写 commit 一个文件后回调 (hashed_now, total)。
    语义为「本次需要计算的文件数」,不含缓存命中项;调用方(异步 job)自行节流
    写 Redis。回调异常不影响扫描(_emit_progress 内部吞掉)。
    """
    scope = [] if is_system_admin else [Folder.is_sensitive.is_(False)]
    base_where = (
        Folder.project_id == project_id,
        Asset.deleted_at.is_(None),
        Asset.size_bytes > 0,  # 0 字节占位文件不参与(§3.2)
        *scope,
    )

    # ── 阶段 1:SQL 预过滤,size 相同且 count>=2 的 size 集合 ──
    total_active_files = int((await db.execute(
        select(func.count())
        .select_from(Asset)
        .join(Folder, Asset.folder_id == Folder.id)
        .where(*base_where)
    )).scalar_one())
    size_rows = await db.execute(
        select(Asset.size_bytes)
        .join(Folder, Asset.folder_id == Folder.id)
        .where(*base_where)
        .group_by(Asset.size_bytes)
        .having(func.count() >= 2)
    )
    dup_sizes = {int(row[0]) for row in size_rows.all()}
    if not dup_sizes:
        return DuplicateScanResult(
            project_id=project_id, total_active_files=total_active_files,
            candidate_files=0, hashed_now_count=0, groups=[],
        )

    # 全项目目录映射(路径拼接 + is_sensitive 判定;一次载入,量级 = 项目夹数)
    folder_map: dict[uuid.UUID, tuple[uuid.UUID | None, str]] = {}
    sensitive_by_fid: dict[uuid.UUID, bool] = {}
    for row in (await db.execute(
        select(Folder.id, Folder.parent_folder_id, Folder.name, Folder.is_sensitive)
        .where(Folder.project_id == project_id)
    )).all():
        folder_map[row[0]] = (row[1], row[2])
        sensitive_by_fid[row[0]] = bool(row[3])

    # ── 阶段 2:候选资产(size 命中)按需哈希 + 逐个回写 content_hash 缓存 ──
    assets = list((await db.execute(
        select(Asset)
        .join(Folder, Asset.folder_id == Folder.id)
        .where(*base_where, Asset.size_bytes.in_(dup_sizes))
        .order_by(Asset.created_at.asc(), Asset.id.asc())
    )).scalars().all())
    candidates: list[_Candidate] = [
        _Candidate(
            item=DuplicateAssetItem(
                id=a.id,
                folder_id=a.folder_id,
                folder_path=_folder_path_for(folder_map, a.folder_id, a.filename),
                filename=a.filename,
                size_bytes=int(a.size_bytes),
                content_type=a.content_type,
                created_at=a.created_at,
                user_labels=list(a.user_labels or []),
                notes=a.notes,
                is_sensitive=sensitive_by_fid.get(a.folder_id, False),
            ),
            minio_bucket=a.minio_bucket,
            minio_key=a.minio_key,
            content_hash=a.content_hash,
        )
        for a in assets
    ]

    asset_by_id: dict[uuid.UUID, Asset] = {a.id: a for a in assets}
    sem = asyncio.Semaphore(HASH_CONCURRENCY)

    async def _hash_task(cand: _Candidate) -> tuple[_Candidate, str | None]:
        """单文件哈希(线程池内同步 boto3);失败返回 None 不中断整扫(§6)。"""
        async with sem:
            try:
                digest = await asyncio.to_thread(
                    compute_stream_sha256, presign, cand.minio_bucket, cand.minio_key,
                )
            except Exception as e:
                log.warning("dup scan hash fail project=%s asset=%s file=%r: %s",
                            project_id, cand.item.id, cand.item.filename, e)
                return cand, None
            return cand, digest

    hashed_now = 0
    failed_assets: list[DuplicateFailedItem] = []
    to_hash = [c for c in candidates if c.content_hash is None]
    # progress 首回调:total = 本次需要算哈希的候选数(缓存命中项不计入,§4.4)
    _emit_progress(progress_cb, 0, len(to_hash))
    if to_hash:
        # as_completed + 主协程串行 commit:哈希并发 4,回写逐个落库(中断不丢已算)
        for coro in asyncio.as_completed([_hash_task(c) for c in to_hash]):
            cand, digest = await coro
            if digest is None:
                failed_assets.append(DuplicateFailedItem(
                    asset_id=str(cand.item.id), filename=cand.item.filename, reason="read_failed",
                ))
                continue
            cand.content_hash = digest
            asset_by_id[cand.item.id].content_hash = digest
            hashed_now += 1
            await db.commit()
            _emit_progress(progress_cb, hashed_now, len(to_hash))

    # ── 阶段 3:按 content_hash 分组(>=2),组内 (created_at, id) 升序 ──
    by_hash: dict[str, list[_Candidate]] = {}
    for c in candidates:
        if c.content_hash is not None:
            by_hash.setdefault(c.content_hash, []).append(c)

    groups: list[DuplicateGroup] = []
    for content_hash, items in by_hash.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda c: (c.item.created_at, c.item.id))
        keep, removes = items[0], items[1:]
        groups.append(DuplicateGroup(
            content_hash=content_hash,
            size_bytes=keep.item.size_bytes,
            keep=keep.item,
            remove=[r.item for r in removes],
            merged_labels=merge_user_labels(
                keep.item.user_labels, [r.item.user_labels for r in removes],
            ),
            reclaimable_bytes=sum(r.item.size_bytes for r in removes),
        ))
    groups.sort(key=lambda g: (g.keep.created_at, g.keep.id))

    return DuplicateScanResult(
        project_id=project_id,
        total_active_files=total_active_files,
        candidate_files=len(candidates),
        hashed_now_count=hashed_now,
        groups=groups,
        failed_assets=failed_assets,
    )


# ─── 清理 ─────────────────────────────────────────────────────────────────────


async def clean_project_duplicates(
    db: AsyncSession,
    permissions: PermissionsService,
    presign: PresignService,
    audit: AuditService,
    *,
    project_id: uuid.UUID,
    groups: list[DuplicateCleanGroupIn],
    actor_user_id: uuid.UUID | None = None,
    is_system_admin: bool = False,
    ctx: dict[str, Any] | None = None,
) -> DuplicateCleanResult:
    """逐组严格重校验(不盲信前端快照)→ 先并标签后逐个物理删除 → 汇总审计。

    校验序(§5.5):归属(not_found / wrong_project)→ sensitive_forbidden(非 admin,
    任一项命中整组跳过)→ hash_mismatch(任一项空或不等组哈希)→ keep_not_earliest
    (keep 非组内 (created_at, id) 最早)。执行序(§6):先 commit 合并标签再删除,
    保证单文件 purge 失败也不丢标签。
    """
    skipped: list[DuplicateFailedItem] = []
    failed: list[DuplicateFailedItem] = []
    deleted_count = 0
    reclaimed_bytes = 0
    merged_group_count = 0

    all_ids: set[uuid.UUID] = set()
    for g in groups:
        all_ids.add(g.keep_asset_id)
        all_ids.update(g.remove_asset_ids)

    found: dict[uuid.UUID, tuple[Asset, Folder]] = {}
    if all_ids:
        rows = await db.execute(
            select(Asset, Folder)
            .join(Folder, Asset.folder_id == Folder.id)
            .where(Asset.id.in_(all_ids), Asset.deleted_at.is_(None))
        )
        for row in rows.all():
            asset_row: Asset = row[0]
            folder_row: Folder = row[1]
            found[asset_row.id] = (asset_row, folder_row)

    for g in groups:
        keep_id = g.keep_asset_id
        # remove 内部去重,并防 keep 混入 remove(混入会让 purge 删掉保留件)
        remove_ids: list[uuid.UUID] = []
        seen_ids: set[uuid.UUID] = set()
        for rid in g.remove_asset_ids:
            if rid != keep_id and rid not in seen_ids:
                seen_ids.add(rid)
                remove_ids.append(rid)

        keep_hit = found.get(keep_id)
        if keep_hit is None:
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=str(keep_id), reason="not_found",
            ))
            continue
        keep_row, keep_folder = keep_hit
        if keep_folder.project_id != project_id:
            # 不回真实文件名(跨项目存在性/属性预言脱敏,对齐 not_found 零泄露口径)
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=str(keep_id), reason="wrong_project",
            ))
            continue

        removes: list[tuple[uuid.UUID, Asset, Folder]] = []
        skip_reason: str | None = None
        for rid in remove_ids:
            hit = found.get(rid)
            if hit is None:
                skip_reason = "not_found"
                break
            asset_row, folder_row = hit
            if folder_row.project_id != project_id:
                skip_reason = "wrong_project"
                break
            removes.append((rid, asset_row, folder_row))
        if skip_reason is not None:
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=keep_row.filename, reason=skip_reason,
            ))
            continue

        # sensitive 红线:非 admin 且任一项在敏感目录 → 整组跳过(不删不并;
        # 文件名脱敏,不给无权限者敏感素材名,对齐 scan 零泄露口径)
        if not is_system_admin and (
            keep_folder.is_sensitive or any(f.is_sensitive for _r, _a, f in removes)
        ):
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=str(keep_id), reason="sensitive_forbidden",
            ))
            continue

        # content_hash 一致性:任一项为空或不等于组哈希 → 整组跳过
        if keep_row.content_hash is None or keep_row.content_hash != g.content_hash or any(
            a.content_hash is None or a.content_hash != g.content_hash for _r, a, _f in removes
        ):
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=keep_row.filename, reason="hash_mismatch",
            ))
            continue

        # keep 必须是组内 (created_at, id) 最早(并发/篡改防御)
        group_rows = [(keep_row, keep_folder), *((a, f) for _r, a, f in removes)]
        earliest = min(group_rows, key=lambda pair: (pair[0].created_at, pair[0].id))
        if earliest[0].id != keep_id:
            skipped.append(DuplicateFailedItem(
                asset_id=str(keep_id), filename=keep_row.filename, reason="keep_not_earliest",
            ))
            continue

        # ① 先合并 user_labels 到 keep 并 commit(先保标签再删文件,§6)
        keep_labels = list(keep_row.user_labels or [])
        merged = merge_user_labels(
            keep_labels, [list(a.user_labels or []) for _r, a, _f in removes],
        )
        if merged != keep_labels:
            keep_row.user_labels = merged
            await db.commit()
            merged_group_count += 1

        # ② 逐个物理删除;单文件失败记 failed 继续后续(§5.5)
        for rid, remove_row, _f in removes:
            try:
                snapshot = await purge_active_asset(
                    db=db, permissions=permissions, presign=presign, audit=audit,
                    asset_id=rid, actor_user_id=actor_user_id,
                    audit_details={
                        "source": "duplicate_cleanup",
                        "kept_asset_id": str(keep_id),
                        "content_hash": g.content_hash,
                    },
                )
            except PurgeIncompleteError as e:
                log.warning("dup clean purge incomplete project=%s asset=%s: %s",
                            project_id, rid, e)
                failed.append(DuplicateFailedItem(
                    asset_id=str(rid), filename=remove_row.filename, reason="purge_incomplete",
                ))
                continue
            except Exception as e:
                log.warning("dup clean purge fail project=%s asset=%s: %s", project_id, rid, e)
                failed.append(DuplicateFailedItem(
                    asset_id=str(rid), filename=remove_row.filename, reason="purge_failed",
                ))
                continue
            if snapshot is None:
                # 行已不存在(并发删除窗口)——非本次动作删除,计失败不计释放
                failed.append(DuplicateFailedItem(
                    asset_id=str(rid), filename=remove_row.filename, reason="already_gone",
                ))
                continue
            deleted_count += 1
            reclaimed_bytes += int(remove_row.size_bytes)

    # ── 汇总审计(audit.write 独立 session 自带 commit,只在此调一次;
    #    ctx 展开补 request_ip/user_agent,与路由层 access_denied 同口径;缺省不带)──
    await audit.write(
        event_type="project_duplicates_cleaned",
        actor_user_id=actor_user_id,
        target_project_id=project_id,
        details={
            "project_id": str(project_id),
            "group_count": len(groups),
            "deleted_count": deleted_count,
            "reclaimed_bytes": reclaimed_bytes,
            "failed_count": len(failed),
            "skipped_count": len(skipped),
        },
        **(ctx or {}),
    )

    return DuplicateCleanResult(
        deleted_count=deleted_count,
        reclaimed_bytes=reclaimed_bytes,
        merged_group_count=merged_group_count,
        skipped=skipped,
        failed=failed,
    )
