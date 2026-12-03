"""asset-stats router — 文件数量统计端点(2026-12-03 asset-count-stats §3/§5)。

  GET /api/v1/admin/stats/assets — 按项目分行的四分类计数(生活图文/口播视频/
  生活视频/其他)+ 全选项目汇总;守门 require_upload_stats_viewer
  (is_org_admin ∨ (stats_viewer ∧ upload_stats_viewer),系统 admin 直通)。

**文件数量统计 = 当前库存**:与 upload_stats.py 的唯一差异是**没有
date_from/date_to 参数**,调 service 传 from_dt=None/to_dt=None → 计数 SQL
不加任何 created_at 谓词,包含全部历史资产(§5 语义区别);权限与口径完全
沿用上传统计(§8 D1:复用 upload_stats_viewer 授权,不新增 flag;D3:分类
livp > 口播视频 > 生活视频 > 图片、folder 级零泄露、软删/归档排除与窗口版
逐字一致,service 单点实现无双份查询)。project_ids 单参数逗号串契约照抄:
空串/缺省 = 全部 in-scope;不可见/归档/已删 id 静默丢弃(不 403 防探测);
非法 UUID 422;上限 200,超限 422。独立 router(不堆进 1100+ 行的 admin.py,
usage_stats 先例);只读端点,无写入副作用。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.deps import (
    CurrentUser,
    get_is_system_admin,
    get_permissions,
    require_upload_stats_viewer,
)
from app.models import UploadStatsOut
from app.services.permissions import PermissionsService
from app.services.upload_stats import UploadStatsService, parse_project_ids

router = APIRouter()


@router.get("/assets", response_model=UploadStatsOut)
async def asset_stats(
    project_ids: str | None = Query(  # noqa: B008
        None,
        description="逗号分隔项目 id(单参数契约);空串/缺省 = 全部 in-scope 项目;"
        "不可见/归档/已删 id 静默丢弃;上限 200",
    ),
    db: AsyncSession = Depends(get_db),  # noqa: B008  FastAPI DI,repo 全量同款
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008
    user: CurrentUser = Depends(require_upload_stats_viewer),  # noqa: B008
    is_admin: bool = Depends(get_is_system_admin),  # noqa: B008  决定 folder_filter 直通
) -> UploadStatsOut:
    """文件数量统计(需求 §5):当前库存,不按 created_at 过滤(含全部历史)。

    分类优先级 livp > 口播视频 > 生活视频 > 图片(livp/图片并入「生活图文」);
    软删资产与归档/软删项目不计数;数据权限 = 盲搜同款 folder 级零泄露
    (系统 admin 直通);排序 total desc → project_name asc。权限与口径完全
    沿用上传统计(D1/D3,§8),唯一差异 = 无时间窗(当前库存,response_model
    与 /stats/uploads 共用 UploadStatsOut 单 schema)。
    """
    selected_ids = parse_project_ids(project_ids)
    data = await UploadStatsService(db).stats(
        from_dt=None,  # 双 None = 当前库存(含全部历史),与上传统计的语义差异点
        to_dt=None,
        project_ids=selected_ids,
        user_subject=user.subject,
        is_admin=is_admin,
        permissions=permissions,
    )
    return UploadStatsOut(**data)
