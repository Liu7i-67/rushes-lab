"""归档打包分层 OpenFGA can_download — folder 级并发校验 + 单资产降级 + 快速熔断。

拆分自 app/services/archive_download.py(pc-project-explorer 方案 §5.3 第 9 条第 4 款;
纯结构重构,全部符号经主模块 re-export,外部 import 面不变)。permissions 服务实例由
调用方传入(app.state 单例,deps.get_permissions),本层不建 client(仓库铁律:
外部依赖一律 app.state 接线)。
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import HTTPException

from app.services.permissions import PermissionsService

# 单资产降级 FGA 检查并发上限(§5.3 第 9 条第 4 款)
_FGA_CHECK_CONCURRENCY = 20


# ─── 分层 OpenFGA can_download(§5.3 第 9 条第 4 款)───────────────────────────
async def _layered_can_download(
    permissions: PermissionsService,
    user_subject: str,
    *,
    is_system_admin: bool,
    folder_rows: dict[str, Any],
    assets_by_folder: dict[str, list[str]],
    max_files: int,
) -> tuple[dict[str, bool], list[str]]:
    """分层校验:先对涉事 distinct folders 并发查 can_download —— 命中 True 的
    文件夹内全部活跃资产按 FGA 推导规则(store.fga.yaml:asset.can_download =
    explicit_downloader or can_download from parent)数学等价直接放行,一个含
    800 文件、15 子目录的夹只需 15 次 check 而非 800 次;folder 未命中的残留资产
    按 Semaphore(20) 降级做单资产 asset#can_download(explicit_downloader 依然
    生效),未通过者归 denied。

    快速熔断:folder 级放行数已 > max_files → 直接 400(省无意义后续检查);
    残留数 > max_files*3(极端防滥用护栏)→ 残留全部归 denied(总量必然超限,
    逐个 check 纯属 OpenFGA 调用放大)。
    返回 (folder_id -> can_download 映射, denied asset id 列表)。
    """
    folder_ids = sorted(assets_by_folder)
    if is_system_admin:
        return dict.fromkeys(folder_ids, True), []
    sem = asyncio.Semaphore(_FGA_CHECK_CONCURRENCY)

    async def _check_folder(fid: str) -> tuple[str, bool]:
        row = folder_rows.get(fid)
        if row is None:
            return fid, False  # 防御:夹行缺失(并发删除竞态)按无权限
        obj_type = "sensitive_folder" if row.is_sensitive else "folder"
        async with sem:
            ok = await permissions.check(
                user_subject=user_subject,
                relation="can_download",
                object_type=obj_type,
                object_id=fid,
            )
        return fid, ok

    results = await asyncio.gather(*(_check_folder(f) for f in folder_ids))
    folder_ok = {fid: ok for fid, ok in results}
    folder_allowed_count = sum(
        len(assets_by_folder[f]) for f, ok in folder_ok.items() if ok
    )
    if folder_allowed_count > max_files:
        raise HTTPException(
            400,
            f"所选内容包含超过 {max_files} 个文件,超出单次打包上限,请分目录或分批下载",
        )
    residual = [
        aid for f, aids in assets_by_folder.items() if not folder_ok.get(f) for aid in aids
    ]
    if not residual:
        return folder_ok, []
    if len(residual) > max_files * 3:
        # 极端防滥用护栏:直接限制(总量必然超 max_files,逐个 check 无意义)
        return folder_ok, residual

    async def _check_asset(aid: str) -> tuple[str, bool]:
        async with sem:
            ok = await permissions.check(
                user_subject=user_subject,
                relation="can_download",
                object_type="asset",
                object_id=aid,
            )
        return aid, ok

    asset_results = await asyncio.gather(*(_check_asset(a) for a in residual))
    denied = [aid for aid, ok in asset_results if not ok]
    return folder_ok, denied
