"""项目重复文件检测/清理的结果与入落数据类 — 方案 §5.5(与 duplicate_cleanup.py 配套)。

只放纯数据结构(响应 Pydantic 模型在 routers/projects.py,from_attributes 直读本
模块 dataclass);业务流在 services/duplicate_cleanup.py。拆分动因:单文件 ≤500
行约束(docs 方案 §5.5 工作包注记),同仓先例 archive_download_dto.py。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime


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
