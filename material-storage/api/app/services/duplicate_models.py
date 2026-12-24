"""项目重复文件检测/清理的结果与入落数据类 — 方案 §5.5(与 duplicate_cleanup.py 配套)。

只放纯数据结构(响应 Pydantic 模型在 routers/projects.py,from_attributes 直读本
模块 dataclass);业务流在 services/duplicate_cleanup.py。拆分动因:单文件 ≤500
行约束(docs 方案 §5.5 工作包注记),同仓先例 archive_download_dto.py。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class DuplicateFailedItem:
    """failed_assets / skipped / failed 统一形状(前端逐字契约:{asset_id, filename, reason})。"""

    asset_id: str
    filename: str
    reason: str


@dataclass(slots=True)
class DuplicateAssetItem:
    """重复组内单文件明细(folder_path 为「父链目录名/文件名」,根链为文件名本身)。"""

    id: uuid.UUID
    folder_id: uuid.UUID
    folder_path: str
    filename: str
    size_bytes: int
    content_type: str | None
    created_at: datetime
    user_labels: list[str]
    notes: str | None
    is_sensitive: bool


@dataclass(slots=True)
class DuplicateGroup:
    """单个重复组:keep 恒为组内 (created_at, id) 最早一张,remove 为其余待删项。"""

    content_hash: str
    size_bytes: int
    keep: DuplicateAssetItem
    remove: list[DuplicateAssetItem]
    merged_labels: list[str]
    reclaimable_bytes: int


@dataclass(slots=True)
class DuplicateScanResult:
    """扫描结果(统计派生字段以 property 供路由层 from_attributes 直读)。"""

    project_id: uuid.UUID
    total_active_files: int
    candidate_files: int
    hashed_now_count: int
    groups: list[DuplicateGroup]
    failed_assets: list[DuplicateFailedItem] = field(default_factory=list)

    @property
    def duplicate_group_count(self) -> int:
        return len(self.groups)

    @property
    def duplicate_file_count(self) -> int:
        return sum(len(g.remove) for g in self.groups)

    @property
    def reclaimable_bytes(self) -> int:
        return sum(g.reclaimable_bytes for g in self.groups)


@dataclass(slots=True)
class DuplicateCleanGroupIn:
    """清理入参单组(路由层 Pydantic 同构模型转换而来)。"""

    keep_asset_id: uuid.UUID
    remove_asset_ids: list[uuid.UUID]
    content_hash: str


@dataclass(slots=True)
class DuplicateCleanResult:
    """清理结果:skipped = 校验不过整组跳过;failed = 校验过但单文件 purge 失败。"""

    deleted_count: int
    reclaimed_bytes: int
    merged_group_count: int
    skipped: list[DuplicateFailedItem] = field(default_factory=list)
    failed: list[DuplicateFailedItem] = field(default_factory=list)


# ─── 序列化辅助(duplicate-scan-async 方案 §4.5)───────────────────────────────


def _serialize_asset(item: DuplicateAssetItem) -> dict[str, Any]:
    """单文件明细 → 纯 dict(与 routers/projects.DuplicateAssetItem 字段同构:
    uuid → str、datetime → .isoformat,其余标量原样)。"""
    return {
        "id": str(item.id),
        "folder_id": str(item.folder_id),
        "folder_path": item.folder_path,
        "filename": item.filename,
        "size_bytes": item.size_bytes,
        "content_type": item.content_type,
        "created_at": item.created_at.isoformat(),
        "user_labels": list(item.user_labels),
        "notes": item.notes,
        "is_sensitive": item.is_sensitive,
    }


def serialize_scan_result(result: DuplicateScanResult) -> dict[str, Any]:
    """扫描结果 → 与 routers/projects.DuplicateScanOut 字段同构的纯 dict(§4.5)。

    供 worker job 写 Redis 状态键(ms:dup_scan:{job_id});状态端点用
    DuplicateScanOut.model_validate(dict) 反序列化 —— pydantic 会把 str 再校验回
    UUID / datetime。统计三键(duplicate_group_count / duplicate_file_count /
    reclaimable_bytes)直读 ScanResult 上的 property,字段名与路由层 Pydantic
    模型逐字对齐,不得改名。
    """
    return {
        "project_id": str(result.project_id),
        "total_active_files": result.total_active_files,
        "candidate_files": result.candidate_files,
        "hashed_now_count": result.hashed_now_count,
        "duplicate_group_count": result.duplicate_group_count,
        "duplicate_file_count": result.duplicate_file_count,
        "reclaimable_bytes": result.reclaimable_bytes,
        "groups": [
            {
                "content_hash": g.content_hash,
                "size_bytes": g.size_bytes,
                "keep": _serialize_asset(g.keep),
                "remove": [_serialize_asset(r) for r in g.remove],
                "merged_labels": list(g.merged_labels),
                "reclaimable_bytes": g.reclaimable_bytes,
            }
            for g in result.groups
        ],
        "failed_assets": [
            {
                "asset_id": f.asset_id,
                "filename": f.filename,
                "reason": f.reason,
            }
            for f in result.failed_assets
        ],
    }
