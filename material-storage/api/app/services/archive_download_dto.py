"""归档打包 DTO 层 — Schema / 选中集 canonical / manifest 与作业记录载荷 / 响应回放 / ZIP 文件名。

拆分自 app/services/archive_download.py(pc-project-explorer 方案 §5.3 第 9 条;纯结构
重构,全部符号经主模块 re-export,外部 import 面不变)。本层只做纯载荷与文件名逻辑,
不触 DB / FGA / Settings。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.workers.batch_download import canonical_ids, sanitize_zip_segment

# skipped id 回显上限(响应只回前 50 个 id 供前端对照,计数回全量;防侧信道放大)
_MAX_SKIPPED_IDS_ECHO = 50


# ─── Schema(端点直接引用;定义在本模块,不进 models/__init__.py)───────────────
class ArchiveDownloadLinkIn(BaseModel):
    """整夹/混合多选打包入参:folder_ids(≤200)+ asset_ids(≤1000)任意组合;
    创建(不带 resume_key)与轮询(带 resume_key)同形;retry 为 failed 后手动重试
    (清失败标记重新派发,不受标记 TTL 拘束)。"""

    folder_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    as_attachment: bool = False
    resume_key: str | None = None
    retry: bool = False

    @model_validator(mode="after")
    def _non_empty(self) -> Self:
        if not self.folder_ids and not self.asset_ids:
            raise ValueError("folder_ids 与 asset_ids 不能同时为空")
        return self


class ArchiveDownloadLinkOut(BaseModel):
    """三态同形响应:url/expires_in 仅 ready;跳过列表只回 id 不回文件名(防侧信道:
    本端点不能成为用随机 UUID 探测敏感夹文件名的新通道,前端用自己已加载的条目名
    渲染提示),skipped_no_permission 最多前 50 个 id,计数回全量。"""

    status: Literal["ready", "packing", "failed"]
    key: str
    url: str | None = None
    expires_in: int | None = None
    filename: str
    total_files: int = 0
    skipped_no_permission_count: int = 0
    skipped_no_permission: list[uuid.UUID] = Field(default_factory=list)
    skipped_missing_count: int = 0
    livp_raw_count: int = 0
    retry_after_seconds: int | None = None


# ─── 选中集 canonical(§5.3 第 9 条第 2 款)────────────────────────────────────
def canonical_archive_selection(folder_ids: Any, asset_ids: Any) -> dict[str, list[str]]:
    """选中集 canonical 形态:{"f": 去重升序 folder ids, "a": 去重升序 asset ids}。

    resume 轮询轻校验与 denied 审计去重共用同一摘要口径(与请求顺序/重复项无关)。
    """
    return {"f": canonical_ids(folder_ids), "a": canonical_ids(asset_ids)}


def archive_audited_key(user_id: str, selection_sig: dict[str, list[str]]) -> str:
    """denied 审计去重键(SETNX EX 1800;键形态与扁平批量 batch_audited_key 同构,
    摘要材料加 "archive|" 前缀 + f/a 两段 —— 归档与扁平、不同选集互不折叠)。"""
    material = "archive|" + json.dumps(
        selection_sig, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return f"batchzip:audited:{user_id}:sel:{digest}"


# ─── manifest / 作业记录 / 响应回放(端点六步机制共用件)────────────────────────
def archive_manifest_payload(
    entries: list[tuple[str, str]], empty_dirs: list[str],
) -> dict[str, Any]:
    """`batchzip:manifest:{key}` 载荷(worker 只认这个形态;TTL=JOB_RECORD_TTL 由
    端点写入时指定)。entries 为 (asset_id, rel_dir) 对;empty_dirs 为空子目录
    rel_dir 列表(worker 以目录条目保留)。"""
    return {
        "entries": [{"asset_id": aid, "rel_dir": rel} for aid, rel in entries],
        "empty_dirs": list(empty_dirs),
    }


def archive_record_payload(
    *,
    selection_sig: dict[str, list[str]],
    bucket: str,
    key: str,
    filename: str,
    entries: list[tuple[str, str]],
    empty_dirs: list[str],
    skipped_no_permission: list[str],
    skipped_missing_count: int,
    livp_raw_count: int,
    total_files: int,
) -> dict[str, Any]:
    """`batchzip:job:{user}:{key}` 作业记录:resume 轻校验(selection_sig)+
    三态响应回放(filename/skipped/total)+ manifest 过期重建(entries/empty_dirs)
    全靠它;entries 落 JSON 友好形态([aid, rel] 二元列表)。"""
    return {
        "bucket": bucket,
        "key": key,
        "filename": filename,
        "selection_sig": selection_sig,
        "entries": [[aid, rel] for aid, rel in entries],
        "empty_dirs": list(empty_dirs),
        "total_files": total_files,
        "skipped_no_permission": list(skipped_no_permission),
        "skipped_missing_count": skipped_missing_count,
        "livp_raw_count": livp_raw_count,
        "created_at": datetime.now(UTC).isoformat(),
    }


def archive_out_from_record(
    status: str, key: str, record: dict[str, Any], retry_after: int | None = None,
) -> ArchiveDownloadLinkOut:
    """作业记录 → 三态响应(轮询回放路径)。livp_raw_count_actual(job 回写的实际
    计数)优先,缺失回落静态判定值 —— 与扁平批量同契约(定稿 §6.2 第 6 步)。"""
    actual = record.get("livp_raw_count_actual")
    skipped_raw = [str(s) for s in (record.get("skipped_no_permission") or [])]
    count = record.get("skipped_no_permission_count")
    skipped_ids: list[uuid.UUID] = []
    for s in skipped_raw[:_MAX_SKIPPED_IDS_ECHO]:
        skipped_ids.append(uuid.UUID(s))
    return ArchiveDownloadLinkOut(
        status=status,
        key=key,
        filename=str(record.get("filename") or ""),
        total_files=int(record.get("total_files") or len(record.get("entries") or [])),
        skipped_no_permission_count=(
            int(count) if count is not None else len(skipped_raw)
        ),
        skipped_no_permission=skipped_ids,
        skipped_missing_count=int(record.get("skipped_missing_count") or 0),
        livp_raw_count=(
            int(actual) if actual is not None else int(record.get("livp_raw_count") or 0)
        ),
        retry_after_seconds=retry_after,
    )


# ─── ZIP 下载文件名(§5.3 第 9 条第 6 款)───────────────────────────────────────
def archive_filename(
    folder_count: int, asset_count: int, root_folder_name: str | None = None,
) -> str:
    """仅选 1 个文件夹且无散选文件 → `{清洗后根夹名}_{YYYYMMDD-HHMM}.zip`;
    多个文件夹或混合选集 → `打包下载_{N}个文件夹_{M}个文件_{YYYYMMDD-HHMM}.zip`
    (某类为 0 时省略对应段)。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    if folder_count == 1 and asset_count == 0:
        safe = sanitize_zip_segment(root_folder_name or "", "folder")
        return f"{safe}_{stamp}.zip"
    parts = [p for p in (
        f"{folder_count}个文件夹" if folder_count else "",
        f"{asset_count}个文件" if asset_count else "",
    ) if p]
    return f"打包下载_{'_'.join(parts)}_{stamp}.zip"
