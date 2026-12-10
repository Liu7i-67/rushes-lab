"""整夹/混合多选打包 ZIP — 归档选集展开 / 分层 FGA 校验 / 清单与记录纯逻辑(pc-project-explorer 方案 §5.3 第 9 条)。

职责边界(权威方案 docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md):
  本模块只封装纯逻辑与 DB/FGA 读校验,不做 Redis 锁闸 / arq enqueue / head 探测 /
  presign —— 六步机制(轮询 resume 轻校验 / ready 全量复检 + key 收敛 / 锁闸派发)
  归 router 端点(POST /api/v1/folders/archive-download-link),其直接调用本模块:

  - ArchiveDownloadLinkIn / ArchiveDownloadLinkOut —— Schema(定义在 dto 子模块,
    刻意不进 models/__init__.py,避免与并行包改同一文件冲突);
  - canonical_archive_selection —— 选中集 canonical 形态(resume 轻校验与
    denied 审计去重共用同一摘要口径);
  - _expand_archive_targets —— 主入口:子树展开 + 冗余嵌套根剔除 + 路径段
    sanitize + 同级 (1) 去重 + 敏感孤儿分支截断 + rel_dir 构建 + 分层 FGA
    can_download + 上限/体积校验 + 空子目录保留 + ZIP 文件名;
  - archive_manifest_payload / archive_record_payload / archive_out_from_record
    —— manifest 载荷 / 作业记录 / 三态响应回放(router 六步机制用)。

拆分布局(单文件 ≤500 行硬闸;纯结构重构,函数体逐行搬运,外部 import 面零变化):
  - archive_download_dto.py  —— Schema / canonical / manifest 与作业记录载荷 /
    响应回放 / ZIP 文件名;
  - archive_download_tree.py —— 纯树/路径逻辑(嵌套根剔除 / 子树闭包 /
    rel_dir 分配 / 空子目录保留);
  - archive_download_fga.py  —— 分层 OpenFGA can_download;
  - 本模块保留主入口 _expand_archive_targets / audit_archive_denied /
    ArchiveTargetSet / livp·体积 helper,并 re-export 全部原符号(含下划线名,
    既有 tests/test_archive_download_link.py 与并行中的 router 包均按原路径导入)。

OpenFGA 校验走 router 传入的 permissions 服务实例(app.state 单例,deps.get_permissions),
本模块顶层不建 client(仓库铁律:外部依赖一律 app.state 接线)。上限参数读
Settings.archive_download_max_files / archive_download_max_bytes(§5.1,默认
1000 文件 / 10GiB,.env 可调)。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import Asset, Folder, Project
from app.services.permissions import PermissionsService
from app.settings import get_settings
from app.workers.batch_download import AUDITED_TTL, canonical_ids

# ─── 拆分子模块(外部 import 面零变化)─────────────────────────────────────────
from .archive_download_dto import (
    _MAX_SKIPPED_IDS_ECHO,
    ArchiveDownloadLinkIn,
    ArchiveDownloadLinkOut,
    archive_audited_key,
    archive_filename,
    archive_manifest_payload,
    archive_out_from_record,
    archive_record_payload,
    canonical_archive_selection,
)
from .archive_download_fga import (
    _FGA_CHECK_CONCURRENCY,
    _layered_can_download,
)
from .archive_download_tree import (
    _MAX_EMPTY_DIRS,
    _assign_rel_dirs,
    _descendant_closure,
    _first_free_name,
    _folder_fallback,
    _prune_nested_roots,
    _subtree_packed_ids,
    select_archive_empty_dirs,
)

log = logging.getLogger(__name__)

# 拆分 re-export 清单:既有消费方(tests/test_archive_download_link.py、并行中的
# router 归档端点)均按原路径 `from app.services.archive_download import ...` 导入,
# 含下划线私有名 —— 逐一在此列出,保持导入面与拆分前完全一致(__all__ 同时满足
# mypy strict 的 no_implicit_reexport 与 ruff F401)。
__all__ = [
    "_ARCHIVE_LIVP_WEIGHT",
    "_FGA_CHECK_CONCURRENCY",
    "_MAX_EMPTY_DIRS",
    "_MAX_SKIPPED_IDS_ECHO",
    "ArchiveDownloadLinkIn",
    "ArchiveDownloadLinkOut",
    "ArchiveTargetSet",
    "_GiB",
    "_assign_rel_dirs",
    "_descendant_closure",
    "_expand_archive_targets",
    "_first_free_name",
    "_folder_fallback",
    "_is_livp",
    "_layered_can_download",
    "_livp_ready",
    "_prune_nested_roots",
    "_subtree_packed_ids",
    "_weighted_size",
    "archive_audited_key",
    "archive_filename",
    "archive_manifest_payload",
    "archive_out_from_record",
    "archive_record_payload",
    "audit_archive_denied",
    "canonical_archive_selection",
    "log",
    "select_archive_empty_dirs",
]

# 上限读 Settings.archive_download_max_files / archive_download_max_bytes(§5.1,
# 默认 1000 / 10GiB,.env 可调);_GiB 仅用于超限文案的 GB 换算
_GiB = 1024**3
# 折算体积:livp 按 size_bytes x3 计入(解包产物 = 全分辨率 JPEG(HEIC 膨胀 2.5-4x)
# + 转码 MP4;与 assets.py 批量端点 _BATCH_LIVP_WEIGHT 同一口径)
_ARCHIVE_LIVP_WEIGHT = 3


# ─── livp 判定 / 折算体积(与 assets.py 批量端点同口径;router 层不便反向依赖)──
def _is_livp(row: Any) -> bool:
    return (row.filename or "").lower().endswith(".livp")


def _livp_ready(row: Any) -> bool:
    """livp 解包衍生物就绪位(按当时 tags 静态判定;ready 响应以 job 实际计数为准)。"""
    tags = row.tags or {}
    return bool(tags.get("download_zip_key")) and not tags.get("download_zip_failed")


def _weighted_size(row: Any) -> int:
    size = int(row.size_bytes or 0)
    return size * _ARCHIVE_LIVP_WEIGHT if _is_livp(row) else size


# ─── denied 首次逐条审计(与扁平批量 _batch_audit_denied 同契约)───────────────
async def audit_archive_denied(
    redis: Any,
    audit: Any,
    user: Any,
    selection_sig: dict[str, list[str]],
    denied_ids: list[str],
    ctx: dict[str, Any] | None = None,
) -> None:
    """denied 首次逐条审计(与扁平批量 _batch_audit_denied 同契约):Redis SETNX
    EX 1800 去重(窗口 ≥ 前端轮询上限 900s,轮询不重写),去重键按用户 + canonical
    选中集摘要分键(archive_audited_key);SETNX 异常只 log 跳过,审计故障不变 5xx。"""
    if not denied_ids:
        return
    try:
        first = await redis.set(
            archive_audited_key(str(user.id), selection_sig), "1", nx=True, ex=AUDITED_TTL,
        )
    except Exception as e:
        log.warning(
            "archive denied audit dedup fail user=%s denied=%d err=%s",
            user.id, len(denied_ids), e,
        )
        return
    if not first:
        return
    for rid in denied_ids:
        await audit.write(
            event_type="download_denied",
            actor_user_id=user.id,
            target_asset_id=uuid.UUID(rid),
            details={"reason": "openfga can_download false", "kind": "archive_zip"},
            **(ctx or {}),
        )


# ─── 展开结果(首次创建与 ready 复检共用)───────────────────────────────────────
@dataclass(slots=True)
class ArchiveTargetSet:
    """一次全量展开 + 校验通过程的产物。entries 已按 asset_id 升序(compute_archive_key
    与 manifest 写入直接消费);rows 为列值已加载的 detached 行(ready 复检/体积
    复核用)。"""

    entries: list[tuple[str, str]]
    empty_dirs: list[str]
    readiness: dict[str, bool]
    rows: dict[str, Any]
    allowed_ids: list[str]
    denied_ids: list[str]
    missing_count: int
    bucket: str
    filename: str
    livp_raw_count: int

    @property
    def total_files(self) -> int:
        return len(self.entries)


# ─── 主入口(端点首次创建与 ready 全量复检调用)─────────────────────────────────
async def _expand_archive_targets(
    db: AsyncSession,
    permissions: PermissionsService,
    *,
    user: Any,
    is_system_admin: bool,
    folder_ids: Any,
    asset_ids: Any,
    redis: Any | None = None,
    audit: Any | None = None,
    audit_ctx: dict[str, Any] | None = None,
) -> ArchiveTargetSet:
    """归档选集全量展开与校验(§5.3 第 9 条第 3-6 款)。

    步骤:行查询(联表校验项目未逻辑删)→ 同项目/同桶断言 → 全量加载项目目录树
    → 冗余嵌套根剔除 → 根夹/敏感夹 can_view 过滤(不可见敏感夹不展开,零泄露)
    → BFS 分配 sanitize + 同级去重 rel_dir(敏感孤儿分支截断)→ 展开目录活跃
    文件 加 显式 asset_ids(已在展开目录不重复入 ZIP 根)→ 分层 can_download
    (快速熔断 + Semaphore(20) 降级)→ 全无权限 403(audit)/超限 400/体积 400
    → 空子目录保留(≤500)→ readiness / ZIP 文件名。

    redis + audit 提供时 denied 走 SETNX 去重审计(端点六步机制接线);缺省仅抛 403
    (离线单测路径)。
    """
    settings = get_settings()
    max_files = int(settings.archive_download_max_files)
    max_bytes = int(settings.archive_download_max_bytes)
    max_gb = max(1, max_bytes // _GiB)

    sel_f = canonical_ids(folder_ids)
    sel_a = canonical_ids(asset_ids)

    # ── 1) 行查询:所选 Folder 行 + 显式活跃 Asset 行(联表校验项目未逻辑删)────
    folder_rows: dict[str, Any] = {}
    if sel_f:
        res_f = await db.execute(
            select(Folder)
            .join(Project, Folder.project_id == Project.id)
            .where(
                Folder.id.in_([uuid.UUID(x) for x in sel_f]),
                Project.deleted_at.is_(None),
            )
        )
        folder_rows = {str(r.id): r for r in res_f.scalars().all()}
    asset_rows: dict[str, Any] = {}
    if sel_a:
        res_a = await db.execute(
            select(Asset)
            .join(Folder, Asset.folder_id == Folder.id)
            .join(Project, Folder.project_id == Project.id)
            .where(
                Asset.id.in_([uuid.UUID(x) for x in sel_a]),
                Asset.deleted_at.is_(None),
                Project.deleted_at.is_(None),
            )
        )
        asset_rows = {str(r.id): r for r in res_a.scalars().all()}
    if not folder_rows and not asset_rows:
        raise HTTPException(400, "所选目标不存在或已删除")

    # ── 2) 同项目 / 同桶断言(前端勾选恒为单项目页内,此为防御)───────────────
    explicit_folder_ids = {str(r.folder_id) for r in asset_rows.values()}
    if explicit_folder_ids:
        res_af = await db.execute(
            select(Folder)
            .join(Project, Folder.project_id == Project.id)
            .where(Folder.id.in_([uuid.UUID(x) for x in explicit_folder_ids]),
                   Project.deleted_at.is_(None))
        )
        for r in res_af.scalars().all():
            folder_rows.setdefault(str(r.id), r)
    touched = [r for r in folder_rows.values()
               if str(r.id) in set(sel_f) | explicit_folder_ids]
    project_ids = {str(r.project_id) for r in touched}
    if len(project_ids) > 1:
        raise HTTPException(400, "跨项目打包暂不支持")
    if not project_ids:
        raise HTTPException(400, "所选目标不存在或已删除")
    pid = uuid.UUID(next(iter(project_ids)))
    project = await db.get(Project, pid)
    if project is None or project.deleted_at is not None:
        raise HTTPException(400, "所选目标不存在或已删除")
    bucket = str(project.minio_bucket)

    # ── 3) 全量加载项目目录树(邻接表内存化;目录数万级以内无忧)──────────────
    res_tree = await db.execute(select(Folder).where(Folder.project_id == pid))
    by_id = {str(r.id): r for r in res_tree.scalars().all()}
    children_map: dict[str, list[Any]] = {}
    for r in by_id.values():
        pkey = str(r.parent_folder_id) if r.parent_folder_id is not None else ""
        children_map.setdefault(pkey, []).append(r)
    for lst in children_map.values():
        lst.sort(key=lambda row: (row.name or "", str(row.id)))
    parent_of: dict[str, str | None] = {
        str(r.id): (str(r.parent_folder_id) if r.parent_folder_id is not None else None)
        for r in by_id.values()
    }

    # ── 4) 冗余嵌套根剔除(查无行的所选夹计入 missing)────────────────────────
    missing_count = len([f for f in sel_f if f not in folder_rows])
    missing_count += len([a for a in sel_a if a not in asset_rows])
    kept_roots = _prune_nested_roots(by_id, [f for f in sel_f if f in by_id])

    # ── 5) 可见性预查:展开闭包内敏感夹的 sensitive_folder#can_view(非 admin)
    #         + 非公开项目普通根夹的 folder#can_view(public 直通,业务层口径同
    #         folders.py 列表端点;sensitive 不享受 public 直通)──────────────────
    closure = _descendant_closure(kept_roots, children_map)
    viewable_sensitive: set[str] = set()
    normal_root_checks: list[str] = []
    if not is_system_admin:
        sensitive_ids = [f for f in sorted(closure) if by_id[f].is_sensitive]
        sem = asyncio.Semaphore(_FGA_CHECK_CONCURRENCY)

        async def _check_view(obj_type: str, fid: str) -> tuple[str, bool]:
            async with sem:
                ok = await permissions.check(
                    user_subject=user.subject,
                    relation="can_view",
                    object_type=obj_type,
                    object_id=fid,
                )
            return fid, ok

        view_checks = [_check_view("sensitive_folder", f) for f in sensitive_ids]
        for f in kept_roots:
            row = by_id[f]
            if not row.is_sensitive and str(project.visibility) != "public":
                normal_root_checks.append(f)
        view_checks.extend(_check_view("folder", f) for f in normal_root_checks)
        view_results = await asyncio.gather(*view_checks)
        for fid, ok in view_results:
            if ok:
                viewable_sensitive.add(fid)
    normal_roots_viewable = {
        f for f in kept_roots
        if not by_id[f].is_sensitive
        and (is_system_admin or str(project.visibility) == "public" or f in viewable_sensitive)
    }
    root_ids = [
        f for f in kept_roots
        if f in normal_roots_viewable
        or (by_id[f].is_sensitive and (is_system_admin or f in viewable_sensitive))
    ]
    # 不可见根夹(含敏感根)直接归入未授权不展开 —— 不回显任何 id(零泄露)

    # ── 6) BFS 分配 rel_dir(敏感孤儿分支截断)────────────────────────────────
    rel_dirs = _assign_rel_dirs(
        root_ids, by_id, children_map, viewable_sensitive,
        is_system_admin=is_system_admin,
    )

    # ── 7) 展开目录活跃文件 加 显式 asset_ids ─────────────────────────────────
    candidates: dict[str, tuple[Any, str]] = {}
    expanded_ids = sorted(rel_dirs)
    if expanded_ids:
        res_expanded = await db.execute(
            select(Asset).where(
                Asset.folder_id.in_([uuid.UUID(x) for x in expanded_ids]),
                Asset.deleted_at.is_(None),
            )
        )
        for arow in res_expanded.scalars().all():
            candidates[str(arow.id)] = (arow, rel_dirs[str(arow.folder_id)])
    for aid, row in asset_rows.items():
        # 已在展开目录的不再重复放 ZIP 根(同一条目);夹未展开 → 落 ZIP 根
        candidates.setdefault(aid, (row, ""))
    if not candidates:
        raise HTTPException(400, "所选文件夹内没有可下载的文件")

    # ── 8) 分层 can_download + 最终上限/体积检查 ─────────────────────────────
    assets_by_folder: dict[str, list[str]] = {}
    for aid, (row, _rel) in candidates.items():
        assets_by_folder.setdefault(str(row.folder_id), []).append(aid)
    check_folder_rows = {fid: by_id.get(fid) for fid in assets_by_folder}
    folder_ok, denied_ids = await _layered_can_download(
        permissions, str(user.subject),
        is_system_admin=is_system_admin,
        folder_rows=check_folder_rows,
        assets_by_folder=assets_by_folder,
        max_files=max_files,
    )
    # 允许集 = 候选全集 - 单资产降级检查未过集(folder 未命中的残留资产已全部逐个
    # check:folder 命中 True 的直接放行,残留通过的(explicit_downloader)同样放行)
    denied_set = set(denied_ids)
    allowed_ids = sorted(aid for aid in candidates if aid not in denied_set)
    if redis is not None and audit is not None and denied_ids:
        await audit_archive_denied(
            redis, audit, user, canonical_archive_selection(sel_f, sel_a), denied_ids,
            audit_ctx,
        )
    if not allowed_ids:
        raise HTTPException(403, "所选内容均无下载权限")
    if len(allowed_ids) > max_files:
        raise HTTPException(
            400,
            f"所选内容包含超过 {max_files} 个文件,超出单次打包上限,请分目录或分批下载",
        )
    weighted = [_weighted_size(candidates[aid][0]) for aid in allowed_ids]
    if any(w > max_bytes for w in weighted):
        raise HTTPException(400, f"包含超过 {max_gb}GB 的单个文件,请单独下载该文件")
    if sum(weighted) > max_bytes:
        raise HTTPException(400, f"合计体积超出单次打包上限({max_gb}GB),请分目录或分批下载")

    # ── 9) 空子目录保留(can_download == True 且子树无已入包文件;≤500)───────
    packed_folder_ids = {str(candidates[aid][0].folder_id) for aid in allowed_ids}
    if not is_system_admin:
        pending = sorted(
            fid for fid in rel_dirs
            if fid not in folder_ok and fid not in packed_folder_ids
        )
        if pending:
            sem = asyncio.Semaphore(_FGA_CHECK_CONCURRENCY)

            async def _check_dl(fid: str) -> tuple[str, bool]:
                row = by_id.get(fid)
                if row is None:
                    return fid, False
                obj_type = "sensitive_folder" if row.is_sensitive else "folder"
                async with sem:
                    ok = await permissions.check(
                        user_subject=str(user.subject),
                        relation="can_download",
                        object_type=obj_type,
                        object_id=fid,
                    )
                return fid, ok

            for fid, ok in await asyncio.gather(*(_check_dl(f) for f in pending)):
                folder_ok[fid] = ok
    empty_dirs = select_archive_empty_dirs(
        rel_dirs, folder_ok, packed_folder_ids, parent_of,
        is_system_admin=is_system_admin,
    )

    # ── 10) entries / readiness / ZIP 文件名 ─────────────────────────────────
    entries = [(aid, candidates[aid][1]) for aid in allowed_ids]
    readiness = {
        aid: _livp_ready(candidates[aid][0])
        for aid in allowed_ids if _is_livp(candidates[aid][0])
    }
    livp_raw_count = sum(1 for aid in allowed_ids
                         if _is_livp(candidates[aid][0]) and not readiness[aid])
    root_folder_name = (
        str(by_id[sel_f[0]].name) if len(sel_f) == 1 and not sel_a and sel_f[0] in by_id
        else None
    )
    filename = archive_filename(len(sel_f), len(sel_a), root_folder_name)

    return ArchiveTargetSet(
        entries=entries,
        empty_dirs=empty_dirs,
        readiness=readiness,
        rows=candidates,
        allowed_ids=allowed_ids,
        denied_ids=denied_ids,
        missing_count=missing_count,
        bucket=bucket,
        filename=filename,
        livp_raw_count=livp_raw_count,
    )
