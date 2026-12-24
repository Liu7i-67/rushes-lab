"""projects router — CRUD + OpenFGA enforce + audit 落库(iter4)。

行为:
  POST /projects        — 创建项目(无 enforce;假设是 admin 操作,iter5 SSO 后加 admin check)
                          + bootstrap_project(OpenFGA tuple)+ audit
  GET  /projects        — 返回 user 可见的项目:
                          OpenFGA list_objects(user, can_view, project)
                          UNION project.visibility = 'public'
  GET  /projects/{id}   — check can_view + audit
  逻辑删除(F6,深隐藏+可恢复):
  DELETE /projects/{id}        — 守门 require_project_deleter;置 deleted_at/deleted_by
  GET  /projects/deleted       — 已删除项目分页列表(deleted_at 倒序)
  POST /projects/{id}/restore  — 清空 deleted_at/deleted_by(仅已删除者)
  主列表与详情一律过滤 deleted_at 非空(含 system admin,404)。
  项目置顶(用户私有偏好,2026-10-28):
  POST/DELETE /projects/{id}/pin — 置顶/取消(均 204 幂等;守门 404 同口径;
                          不记 audit —— 决策 D3 私有 UI 偏好非关键操作)
  GET /projects 与详情回填 is_pinned,列表排序置顶优先(created_at desc)。
  项目重复文件检测与清理(2026-12-24 方案 §5.6;同日二次方案把 scan 异步作业化):
  POST /projects/{id}/duplicates/scan — 守门 can_view + duplicate_cleaner 组开关
                          (系统 admin 直通);入队 ms-worker arq 作业
                          run_duplicate_scan_job 后亚秒返回 {job_id} 供轮询,
                          哈希计算与防重入锁 ms:dup_lock:{id} 均移入 worker job
  GET  /projects/{id}/duplicates/scan/status/{job_id} — 轮询作业状态(读
                          Redis ms:dup_scan:{job_id};running/done/failed/not_found)
  POST /projects/{id}/duplicates/clean — 逐组后端重校验后物理删除(§5.5,同步不变)
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from redis.asyncio import Redis
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.tables import (
    Group,
    Project,
    ProjectFolderTemplate,
    ProjectFolderTemplateEntry,
    User,
    UserProjectPin,
)
from app.deps import (
    CurrentUser,
    get_audit,
    get_current_user,
    get_is_system_admin,
    get_permissions,
    get_presign,
    get_request_context,
    require_project_creator,
    require_project_deleter,
)
from app.models import (
    ArtistAccountCreatedOut,
    ProjectCreatedOut,
    ProjectCreateIn,
    ProjectOut,
)
from app.services import duplicate_cleanup, duplicate_models
from app.services.audit import AuditService
from app.services.default_grants import apply_default_template_grants
from app.services.folder_templates import apply_folder_template
from app.services.org import user_is_org_duplicate_cleaner
from app.services.permissions import (
    PermissionsService,
    ProjectRole,
    fmt_subject,
    is_already_exists_error,
    is_not_exists_error,
)
from app.services.presign import PresignService
from app.services.subject_names import resolve_subject_names
from app.services.user_provisioning import (
    ARTIST_GROUP_NAME,
    SOURCE_ARTIST_INLINE,
    provision_local_user,
)

router = APIRouter()
log = logging.getLogger(__name__)

# initial_grants 条数上限(方案 §3.1;批次三模板 items 上限与同一常量,见 admin.py)
INITIAL_GRANTS_MAX = 50

# 非 admin 创建者的强制 bucket(方案 §2.3):前端 NewProjectModal 固定默认值;
# ProjectCreateIn 对 bucket 无约束,不收口则 project creator 可 API 直调把项目
# 指到任意 bucket,后续 presign 全走它
DEFAULT_MINIO_BUCKET = "ms-dev"

# 内嵌艺人账号的固定项目角色(艺人账号内嵌方案 D8:上传/下载/查看,不走
# SubjectPicker、不接受入参指定;admin 不在列 —— 组长无角色分配决策需求)
ARTIST_PROJECT_ROLES: tuple[ProjectRole, ...] = ("uploader", "downloader", "viewer")


@router.post("", response_model=ProjectCreatedOut, status_code=201)
async def create_project(
    payload: ProjectCreateIn,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(require_project_creator),   # 系统 admin 或 组级 project_creator
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> ProjectCreatedOut:
    """创建 project — 系统 admin 或 组级 project_creator(方案 §2.3);必须 payload
    明确指派项目 admin(可以指自己,UI 默认填创建者)。

    organization_id 解析顺序:payload > user.organization_id > settings.default_organization_id;
    **非系统 admin 的创建者强制忽略 payload.organization_id 与 minio_bucket**
    (提权口收口,见下方注释)。
    payload.artist_account 存在时追加内嵌开通艺人账号(艺人账号内嵌方案 §4.1):
    能力校验 → 用户名预检 → 既有建项目流程原样 → 艺人段(建组/建号/授角色)。
    """
    user_id = user.id
    from app.db.tables import Organization, User

    # 提权口收口(方案 §2.3):organization_id 可选且前端从不传,不收口则
    # creator 可 API 直调在任意 org 下建项目并 bootstrap 该 org 关系;bucket 对
    # creator 无约束,可把项目指到任意 bucket 使后续 presign 全走它。
    # 系统 admin 保留两个自由度不动。
    req_org_id = payload.organization_id
    req_bucket = payload.minio_bucket
    if not is_system_admin:
        req_org_id = None
        req_bucket = DEFAULT_MINIO_BUCKET

    # 校验 admin 是真 user(存在 db + active)
    from sqlalchemy import select as _select
    res = await db.execute(_select(User).where(
        User.id == payload.admin_user_id,
        User.is_active.is_(True),
    ))
    admin_user = res.scalar_one_or_none()
    if admin_user is None:
        raise HTTPException(
            400, f"admin user not found:{payload.admin_user_id}(需是已存在的 active user)"
        )

    # 解析 org_id
    org_id = req_org_id
    if org_id is None:
        db_user = await db.get(User, user_id)
        if db_user and db_user.organization_id:
            org_id = db_user.organization_id
        else:
            from app.settings import get_settings
            default = get_settings().default_organization_id
            if default:
                org_id = uuid.UUID(default)
    if org_id is None:
        raise HTTPException(400, "organization_id missing(no payload, no user org, no default)")

    org = await db.get(Organization, org_id)
    if org is None:
        raise HTTPException(400, f"organization {org_id} not found")
    tenant_key = org.feishu_tenant_key or str(org_id)

    # ── 内嵌开通艺人账号:能力校验(艺人账号内嵌方案 §4.1 阶段 2)─────────────────
    # artist_account 存在时端点内加验(依赖 payload 内容,无法用声明式 dep);check
    # 打在 default org 上(get_default_organization 口径,与 require_project_creator
    # deps.py:256-264 及全部既有组 flag 门同构 —— org flag tuple 只写在 default org,
    # 用项目 org 会使非 default org 的存量用户在 dep 通过后被此处误吃 403;项目 org
    # 仅用于建项目本身)。排序理由:权限拒绝优先于下方 DB 前置深校验,403 尽早抛
    # (与阶段 3「既有 400/422 优先于 409」口径不同属有意为之);守门 403 不写 audit
    # (照 deps 惯例)。
    artist_account_in = payload.artist_account
    if artist_account_in is not None:
        from app.services.org import get_default_organization
        default_org = await get_default_organization(db)
        if default_org is None:
            raise HTTPException(500, "no default organization configured")
        _, default_tenant_key = default_org
        artist_allowed = await permissions.is_org_admin(
            user_id=str(user_id), organization_tenant_key=default_tenant_key,
        )
        if not artist_allowed:
            artist_allowed = await permissions.is_org_artist_account_creator(
                user_id=str(user_id), organization_tenant_key=default_tenant_key,
            )
        if not artist_allowed:
            raise HTTPException(
                403,
                "artist account creation not allowed(无内嵌创建艺人账号权限)",
            )

    # ── initial_grants 前置校验(方案 §3.1:全部在建项目行之前,原子无半吊子)──
    # 顺序:条数(422)→ payload 内 (kind,id) 重复(400)→ 存在性(400);
    # roles 空数组 / 非法值已在 Pydantic 层 422(min_length=1 + Literal)。
    initial_grants = payload.initial_grants or []
    if len(initial_grants) > INITIAL_GRANTS_MAX:
        raise HTTPException(
            422,
            f"initial_grants 条数超上限:最多 {INITIAL_GRANTS_MAX} 条,"
            f"收到 {len(initial_grants)} 条",
        )
    seen_subjects: set[tuple[str, uuid.UUID]] = set()
    for i, g in enumerate(initial_grants, start=1):
        if (g.kind, g.id) in seen_subjects:
            raise HTTPException(
                400, f"initial_grants 第 {i} 条主体重复:{g.kind} {g.id}",
            )
        seen_subjects.add((g.kind, g.id))
    if initial_grants:
        grant_user_ids = {g.id for g in initial_grants if g.kind == "user"}
        grant_group_ids = {g.id for g in initial_grants if g.kind == "group"}
        active_user_ids: set[uuid.UUID] = set()
        if grant_user_ids:
            res_users = await db.execute(select(User).where(User.id.in_(grant_user_ids)))
            active_user_ids = {
                u.id for u in res_users.scalars().all() if u.is_active
            }
        existing_group_ids: set[uuid.UUID] = set()
        if grant_group_ids:
            res_groups = await db.execute(
                select(Group.id).where(Group.id.in_(grant_group_ids))
            )
            existing_group_ids = {row[0] for row in res_groups.all()}
        for i, g in enumerate(initial_grants, start=1):
            if g.kind == "user" and g.id not in active_user_ids:
                raise HTTPException(
                    400, f"initial_grants 第 {i} 条主体不存在或未启用:user {g.id}",
                )
            if g.kind == "group" and g.id not in existing_group_ids:
                raise HTTPException(
                    400, f"initial_grants 第 {i} 条主体不存在:group {g.id}",
                )

    # ── 目录模板前置校验(方案 §4.2:在 initial_grants 校验段之后、DB 写入之前;
    # 模板不存在 / 跨 org → 400,不传 / null = 现状零回归)───────────────────────
    folder_template: ProjectFolderTemplate | None = None
    template_entry_paths: list[str] = []
    if payload.folder_template_id is not None:
        folder_template = await db.get(ProjectFolderTemplate, payload.folder_template_id)
        if folder_template is None:
            raise HTTPException(400, f"folder template not found:{payload.folder_template_id}")
        if folder_template.organization_id != org_id:
            raise HTTPException(
                400, "folder template belongs to another organization",
            )
        res_paths = await db.execute(
            select(ProjectFolderTemplateEntry.path)
            .where(ProjectFolderTemplateEntry.template_id == folder_template.id)
            .order_by(ProjectFolderTemplateEntry.path)
        )
        template_entry_paths = [row[0] for row in res_paths.all()]

    # ── 用户名预检(艺人账号内嵌方案 §4.1 阶段 3)────────────────────────────────
    # 最常见的失败(登录名冲突)挡在零副作用阶段(项目未建)。锚点:既有
    # initial_grants / 目录模板前置校验段之后、Project 构造之前 —— 使既有 400/422
    # 校验优先于 409,与现状错误优先级最接近。lower 匹配与登录口径对齐
    # (local_auth.find_user_by_username);消费用 limit(1)+.first() —— 多行命中一律
    # 视为已占用 409(勿 scalar_one_or_none:存量 evan/Evan 大小写共存对会
    # MultipleResultsFound 500)。
    if artist_account_in is not None:
        res_dup = await db.execute(
            select(User)
            .where(func.lower(User.username) == artist_account_in.username.lower())
            .limit(1)
        )
        if res_dup.first() is not None:
            raise HTTPException(
                409,
                detail={"code": "username_taken", "username": artist_account_in.username},
            )

    project = Project(
        id=uuid.uuid4(),
        organization_id=org_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        minio_bucket=req_bucket,
    )
    db.add(project)
    try:
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        err = str(e.orig)
        if "projects_code_key" in err:
            raise HTTPException(409, "项目 code 已存在") from e
        if "organization_id" in err:
            raise HTTPException(400, "organization 不存在或无效") from e
        raise HTTPException(400, "项目创建失败,可能存在唯一性冲突") from e

    # bootstrap:org parent + 指派的项目 admin(可与创建者不同)
    await permissions.bootstrap_project(
        project_id=str(project.id),
        organization_tenant_key=tenant_key,
        creator_user_id=str(admin_user.id),
    )

    # initial_grants 直通(方案 §3.1):逐条逐角色写 OpenFGA。重复 tuple 幂等跳过
    # (admin_user_id 与 initial_grants 重复授 admin 是合理输入);跳过分支不写 audit
    # (与 add_project_member 的 continue-before-audit 现状一致)。OpenFGA 中途失败
    # → 500,与 bootstrap 失败同类同治:项目行已提交但授权部分缺失,成员抽屉手动补授。
    for g in initial_grants:
        subject = fmt_subject(g.kind, str(g.id))
        # 去重 + 固定顺序(用 PROJECT_ROLES;Literal 声明顺序与其不同,勿混用)
        roles = [r for r in PROJECT_ROLES if r in set(g.roles)]
        for role in roles:
            try:
                await permissions.add_project_subject(
                    project_id=str(project.id), subject=subject, role=role,
                )
            except Exception as e:
                if not is_already_exists_error(e):
                    raise
                continue
            # 仅真正写入的记一条,单角色 detail 形状与 add_project_member 对齐,
            # 下游按 event_type 过滤的查询不用改
            await audit.write(
                event_type="project_member_added",
                actor_user_id=user_id,
                target_project_id=project.id,
                details={
                    "subject": subject, "role": role, "kind": g.kind,
                    "via": "initial_grants",
                },
                **ctx,
            )

    # 默认模板直通(方案 §3.1):payload 校验与上面的直通写只认 initial_grants,
    # 默认模板授权由共享 helper 在直通写完成后合并(read 差集天然排除 payload
    # 已写条目,幂等;无默认模板 / items 空 = 现行为不变)。helper 异常与
    # initial_grants 直通写同治:500,项目行已提交、授权缺失,正是 §3.2
    # 「刷新默认权限」的补法。
    await apply_default_template_grants(
        db, permissions, audit,
        org_id=org_id, project_id=project.id,
        actor_user_id=user_id, ctx=ctx,
    )

    # ── 目录模板应用(方案 §4.2;不选模板 = 与现状逐字节一致,零回归)────────────
    # 先把 audit 与响应所需的 ORM 属性全部读入局部变量(六项缺一不可):
    # apply_folder_template 逐条容错的 rollback 会无条件过期 identity_map 中
    # 全部持久态对象(project 与 admin_user 同 session 加载),audit 处任一同步
    # 属性读都会 MissingGreenlet(方案 §1-D3/§4.2)
    project_id_v = project.id
    project_code_v = project.code
    project_name_v = project.name
    project_visibility_v = project.visibility
    admin_user_id_v = admin_user.id
    admin_user_name_v = admin_user.name

    details: dict[str, Any] = {
        "code": project_code_v, "name": project_name_v,
        "visibility": project_visibility_v,
        "admin_user_id": str(admin_user_id_v),
        "admin_name": admin_user_name_v,
        "initial_grants_count": len(initial_grants),
    }
    if folder_template is not None:
        # 模板两值同款入口物化(apply 签名只收纯值,不收 ORM 对象,方案 §5-B7):
        # apply 逐条容错正常返回,但其内部 rollback 已无条件过期 identity_map 中
        # 的 folder_template(同 session 加载),调用之后一律用局部值,再读 ORM
        # 属性即 MissingGreenlet → 500 → project_created audit 丢失
        template_id_v = folder_template.id
        template_name_v = folder_template.name
        applied = await apply_folder_template(
            db, permissions, audit,
            project_id=project_id_v,
            template_id=template_id_v,
            template_name=template_name_v,
            entry_paths=template_entry_paths,
            actor_user_id=user_id,
            ctx=ctx,
        )
        # 有模板才写相关键(未选模板省略而非 null,防 details 恒 null 噪音);
        # audit details 用局部值;failed 截前 10 条 + failed_count 总数(方案 §4.2)
        failed_all: list[dict[str, str]] = applied["failed"]
        details["folder_template_id"] = str(template_id_v)
        details["created_folder_count"] = applied["created_folder_count"]
        details["failed"] = failed_all[:10]
        details["failed_count"] = len(failed_all)

    await audit.write(
        event_type="project_created",
        actor_user_id=user_id,
        target_project_id=project_id_v,
        details=details,
        **ctx,
    )

    # ── 艺人段(艺人账号内嵌方案 §4.1 阶段 5-7;D4:账号只在项目建成后创建,
    # 宁留「项目在、成员缺」也不留孤儿账号)───────────────────────────────────────
    # ⚠ 本段存在 rollback 路径(组名 unique 回查是继续执行、建号竞态是失败),
    # rollback 会过期 identity_map 中全部 ORM 对象(session.py 只豁免 commit)——
    # 艺人段所有 FGA 写与 audit 的 project_id 一律用物化局部 project_id_v(:261
    # 同雷物化惯例),禁读 project ORM 属性,否则竞态续行后即 MissingGreenlet 500。
    created_artist: ArtistAccountCreatedOut | None = None
    if artist_account_in is not None:
        # 阶段 5:确保「艺人」组(方案 D5 get-or-create)。撞 name unique(并发自建
        # 竞态)→ rollback → 回查复用;回查路径不写审计不警告(赢家请求同链路刚建
        # 并已写审计)。
        artist_group = (await db.execute(
            select(Group).where(Group.name == ARTIST_GROUP_NAME)
        )).scalar_one_or_none()
        if artist_group is None:
            artist_group = Group(
                name=ARTIST_GROUP_NAME,
                description="系统自动创建：新建项目时内嵌开通的艺人账号默认归入此组",  # noqa: RUF001  全角冒号为方案 §1-D5 钉死字面量,测试断言全角
            )
            db.add(artist_group)
            try:
                await db.commit()
                await db.refresh(artist_group)
            except IntegrityError as e:
                await db.rollback()
                artist_group = (await db.execute(
                    select(Group).where(Group.name == ARTIST_GROUP_NAME)
                )).scalar_one_or_none()
                if artist_group is None:
                    raise HTTPException(500, "艺人组创建失败") from e
            else:
                # group_created(含 source)仅在实际新建组成功时写(方案 D5/D7);
                # 命中既有组 / 竞态回查复用一律不写
                await audit.write(
                    event_type="group_created",
                    actor_user_id=user_id,
                    details={"group_id": str(artist_group.id),
                             "name": ARTIST_GROUP_NAME,
                             "source": SOURCE_ARTIST_INLINE},
                    **ctx,
                )
        else:
            # 命中既有同名组:读该组四个 org flag 置位状态并分级记日志(方案 D5)
            # —— 全空 log.info(常规复用,防 WARNING 常态噪音)/ 任一置位
            # log.warning(真风险才告警,把静默风险变成可观测)。定向读四次
            # read_all_tuples(object_id 为必填参数,传 default org 的 tenant_key,
            # 与阶段 2 口径一致;勿搬 directory.py 私有的 _read_flag_group_ids,
            # 路由私有跨层 import 方向反了)。
            artist_flag_state: dict[str, bool] = {}
            try:
                for _rel in ("project_creator", "project_deleter",
                             "folder_template_manager", "artist_account_creator"):
                    _tuples = await permissions.read_all_tuples(
                        object_type="organization",
                        object_id=default_tenant_key, relation=_rel,
                    )
                    artist_flag_state[_rel] = any(
                        t_user == fmt_subject("group", str(artist_group.id))
                        for t_user, _t_rel, _t_obj in _tuples
                    )
            except Exception as e:
                log.warning("read artist group org flags fail group=%s err=%s",
                            artist_group.id, e)
                artist_flag_state = {}
            if any(artist_flag_state.values()):
                log.warning(
                    "inline artist account: reuse existing group %r id=%s with org "
                    "flags %s —— 该组可能带权限面,勿将其他组改名/预建为「艺人」",
                    ARTIST_GROUP_NAME, artist_group.id, artist_flag_state,
                )
            else:
                log.info(
                    "inline artist account: reuse existing group %r id=%s "
                    "(zero org flags)", ARTIST_GROUP_NAME, artist_group.id,
                )

        # 阶段 6:开通艺人账号(source 与 membership_source 统一 project_artist_inline,
        # 方案 D7)。竞态兜底:provision 内部预检 409 或 insert 撞 username unique
        # **两类都捕获** —— 先 rollback 再重抛结构化 409 带 project_id 供前端引导
        # (照 :198-204 先例;残留态=项目已建+艺人未建,可恢复)。
        try:
            new_user, artist_temp_pw = await provision_local_user(
                db, permissions, audit,
                username=artist_account_in.username,
                name=artist_account_in.name,
                email=None,
                groups=[artist_group],
                actor_user_id=user_id,
                ctx=ctx,
                source=SOURCE_ARTIST_INLINE,
                membership_source=SOURCE_ARTIST_INLINE,
            )
        except HTTPException as e:
            # provision 内部预检是纯文本 detail,按文案收窄识别,勿裸捕一切 409
            if e.status_code == 409 and str(e.detail).startswith("登录名已存在"):
                await db.rollback()
                raise HTTPException(
                    409,
                    detail={
                        "code": "username_taken",
                        "username": artist_account_in.username,
                        "project_id": str(project_id_v),
                    },
                ) from e
            raise
        except IntegrityError as e:
            # 按约束名收窄:users.username 走显式命名约束 uq_users_username(迁移
            # 0009),与上方 projects_code_key 的 PG 自动命名机制不同 —— provision
            # 内多次 commit(用户行 + 逐组 GroupMembership),不收窄会把其他唯一
            # 冲突误报成「登录名占用」
            await db.rollback()
            if "uq_users_username" in str(e.orig):
                raise HTTPException(
                    409,
                    detail={
                        "code": "username_taken",
                        "username": artist_account_in.username,
                        "project_id": str(project_id_v),
                    },
                ) from e
            raise

        # 阶段 7:授项目角色 —— 固定 uploader/downloader/viewer(方案 D8),照
        # initial_grants 同款逐角色循环:幂等跳过 is_already_exists_error,每角色
        # 一条 project_member_added,detail 形状与既有 via:"initial_grants" 路径
        # 逐点对齐(via:"artist_inline" 供运维按 via 过滤,合计覆盖整条内嵌链路)。
        # add_project_subject 的 project_id 形参注解为 str,直传 UUID 撞 mypy ——
        # 一律 str(project_id_v)。
        artist_user_id_v = new_user.id
        artist_subject = fmt_subject("user", str(artist_user_id_v))
        for role in ARTIST_PROJECT_ROLES:
            try:
                await permissions.add_project_subject(
                    project_id=str(project_id_v), subject=artist_subject, role=role,
                )
            except Exception as e:
                if not is_already_exists_error(e):
                    raise
                continue
            await audit.write(
                event_type="project_member_added",
                actor_user_id=user_id,
                target_project_id=project_id_v,
                details={
                    "subject": artist_subject, "role": role, "kind": "user",
                    "via": "artist_inline",
                },
                **ctx,
            )

        created_artist = ArtistAccountCreatedOut(
            user_id=artist_user_id_v,
            username=artist_account_in.username,
            name=artist_account_in.name,
            temporary_password=artist_temp_pw,   # 一次性回显,不落 audit / log(D10)
        )

    # db.refresh 仅作响应构造前的兜底(艺人段 rollback 路径会过期 ORM 对象;
    # 失败路径直接 raise,不触碰 ORM 属性,天然安全)
    await db.refresh(project)
    out = ProjectCreatedOut.model_validate(project)
    out.artist_account = created_artist
    return out


async def _fill_project_admins(
    db: AsyncSession,
    permissions: PermissionsService,
    projects: list,
) -> dict[uuid.UUID, list]:
    """对一批 project 批量查 OpenFGA admin 并反查 db name → {project_id: [AdminBrief]}。

    每个 project 一次 OpenFGA list_users(N 次 round-trip,PoC 量级可接受;
    后续可加缓存或一次性 batch)。
    """
    from app.db.tables import User
    from app.models import AdminBrief

    out: dict[uuid.UUID, list] = {}
    all_user_ids: set[str] = set()
    project_to_user_ids: dict[uuid.UUID, list[str]] = {}
    for p in projects:
        ids = await permissions.list_users_with_relation(
            object_type="project", object_id=str(p.id), relation="admin",
        )
        project_to_user_ids[p.id] = ids
        all_user_ids.update(ids)

    name_by_user_id: dict[str, str] = {}
    user_uuids = _parse_uuids(all_user_ids)
    if user_uuids:
        res = await db.execute(
            select(User.id, User.name).where(User.id.in_(user_uuids))
        )
        name_by_user_id = {str(row[0]): row[1] for row in res.all()}

    for pid, ids in project_to_user_ids.items():
        out[pid] = [
            AdminBrief(user_id=uid, name=name_by_user_id.get(uid, uid[:12] + "…"))
            for uid in ids
        ]
    return out


async def _fill_pinned_ids(
    db: AsyncSession,
    user_id: uuid.UUID,
    projects: list[Project],
) -> set[uuid.UUID]:
    """对一批 project 批量查当前 user 已置顶的 id 集合(is_pinned 回填用)。

    一次 in_ 批量查(照 _fill_project_admins 的 User.id.in_ 同款),无 N+1;
    projects 为 ORM 对象(内部逐个取 .id),列表与详情两处回填共用。
    """
    if not projects:
        return set()
    res = await db.execute(
        select(UserProjectPin.project_id).where(
            UserProjectPin.user_id == user_id,
            UserProjectPin.project_id.in_([p.id for p in projects]),
        )
    )
    return {row[0] for row in res.all()}


def _parse_uuids(ids: list[str] | set[str]) -> list[uuid.UUID]:
    """subject_id 字符串 → UUID,容错非法值(老 open_id 存量数据)直接跳过。"""
    out: list[uuid.UUID] = []
    for s in ids:
        try:
            out.append(uuid.UUID(s))
        except ValueError:
            continue
    return out


def _is_uuid_str(s: str) -> bool:
    """s 是否为合法 UUID 字符串(入口校验用)。"""
    try:
        uuid.UUID(s)
    except ValueError:
        return False
    return True


@router.get("", response_model=list[ProjectOut])
async def list_projects(
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    limit: int = 100,
    offset: int = 0,
) -> list[ProjectOut]:
    """返回 user 可见的项目 + 各项目的 admin 列表。

    系统 admin(organization.admin)→ 见全部 active project,无 filter
    普通 user → OpenFGA list_objects(can_view, project) UNION visibility=public
    排序:当前 user 置顶优先(用户私有偏好),置顶间/其余按 created_at desc
    """
    # 置顶谓词绑定当前 user.id(同请求内参数化稳定);置顶恒排最前(方案 §2.4.1)
    pin_exists = exists(
        select(1).where(
            UserProjectPin.user_id == user.id,
            UserProjectPin.project_id == Project.id,
        )
    )
    if is_system_admin:
        stmt = (
            select(Project)
            .where(
                Project.is_archived.is_(False),
                Project.deleted_at.is_(None),   # F6.4:已删除对所有人隐藏
            )
            .order_by(pin_exists.desc(), Project.created_at.desc())
            .limit(limit).offset(offset)
        )
    else:
        member_ids = await permissions.list_objects(
            user_subject=user.subject, relation="can_view", object_type="project",
        )
        member_uuids = [uuid.UUID(s) for s in member_ids]
        stmt = (
            select(Project)
            .where(
                or_(
                    Project.id.in_(member_uuids) if member_uuids else False,
                    Project.visibility == "public",
                ),
                Project.is_archived.is_(False),
                Project.deleted_at.is_(None),   # F6.4:已删除对所有人隐藏
            )
            .order_by(pin_exists.desc(), Project.created_at.desc())
            .limit(limit).offset(offset)
        )
    res = await db.execute(stmt)
    rows = list(res.scalars().all())

    # batch fill admins + my_roles
    admins_by_pid = await _fill_project_admins(db, permissions, rows)
    my_roles_by_pid = await _fill_my_roles(
        permissions, user.subject, rows, is_system_admin=is_system_admin,
    )
    # batch fill is_pinned(用户私有置顶标记;排序与回填同源于 user_project_pins)
    pinned_ids = await _fill_pinned_ids(db, user.id, rows)
    out: list[ProjectOut] = []
    for r in rows:
        po = ProjectOut.model_validate(r)
        po.admins = admins_by_pid.get(r.id, [])
        po.my_roles = my_roles_by_pid.get(r.id, [])
        po.is_pinned = r.id in pinned_ids
        out.append(po)
    return out


# ─── 项目逻辑删除(F6,深隐藏+可恢复)─────────────────────────────────────────
# 本期新 schema 一律内联本文件定义(models/__init__ 由并行任务独占,不碰)


class DeletedProjectOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None = None
    visibility: str
    deleted_at: datetime
    deleted_by: uuid.UUID | None = None
    # deleted_by 反查 users.name(操作人已物理删除时为 None)
    deleted_by_name: str | None = None


class DeletedProjectsPageOut(BaseModel):
    items: list[DeletedProjectOut]
    total: int
    limit: int
    offset: int


@router.get("/deleted", response_model=DeletedProjectsPageOut)
async def list_deleted_projects(
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_project_deleter),
    q: str | None = Query(default=None, description="code/name 不区分大小写子串"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DeletedProjectsPageOut:
    """已删除项目分页列表(F6.5)— deleted_at 倒序;deleted_by_name 由 users join 取。

    路由顺序敏感:必须声明在 GET /{project_id} 之前,否则字面量 "deleted"
    会被该路由的 str 路径参数吞掉(422)。
    """
    conds = [Project.deleted_at.isnot(None)]
    if q:
        pattern = f"%{q}%"
        conds.append(or_(Project.code.ilike(pattern), Project.name.ilike(pattern)))

    total = await db.scalar(
        select(func.count()).select_from(Project).where(*conds)
    )
    rows = (
        await db.execute(
            select(Project, User.name)
            .outerjoin(User, Project.deleted_by == User.id)
            .where(*conds)
            .order_by(Project.deleted_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    items = [
        DeletedProjectOut(
            id=p.id, code=p.code, name=p.name, description=p.description,
            visibility=p.visibility, deleted_at=p.deleted_at,
            deleted_by=p.deleted_by, deleted_by_name=deleter_name,
        )
        for p, deleter_name in rows
    ]
    return DeletedProjectsPageOut(items=items, total=total, limit=limit, offset=offset)


@router.delete("/{project_id}")
async def delete_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(require_project_deleter),   # 不要求目标项目 admin(D2)
    ctx: dict = Depends(get_request_context),
) -> dict:
    """逻辑删除项目(F6.3 / D1 / D10)— 深隐藏+可恢复。

    只置 deleted_at/deleted_by;FGA tuple / minio 桶 / 资产 / 分享链接全不动
    (恢复 = 清空两字段,零成本)。不存在或已删除 → 404(对所有人一致)。
    """
    project = await db.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        raise HTTPException(404, "project not found")
    deleted_at = datetime.now(timezone.utc)
    project.deleted_at = deleted_at
    project.deleted_by = user.id
    await db.commit()
    await audit.write(
        event_type="project_deleted",
        actor_user_id=user.id,
        target_project_id=project_id,
        details={
            "project_id": str(project_id),
            "code": project.code,
            "name": project.name,
            "deleted_by": str(user.id),
        },
        **ctx,
    )
    return {"ok": True, "project_id": str(project_id), "deleted_at": deleted_at}


@router.post("/{project_id}/restore")
async def restore_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(require_project_deleter),
    ctx: dict = Depends(get_request_context),
) -> dict:
    """恢复逻辑删除的项目(F6.6 / D11)— 仅作用于 deleted_at 非空者;否则 404。"""
    project = await db.get(Project, project_id)
    if project is None or project.deleted_at is None:
        raise HTTPException(404, "project not found")
    project.deleted_at = None
    project.deleted_by = None
    await db.commit()
    await audit.write(
        event_type="project_restored",
        actor_user_id=user.id,
        target_project_id=project_id,
        details={
            "project_id": str(project_id),
            "code": project.code,
            "name": project.name,
            "restored_by": str(user.id),
        },
        **ctx,
    )
    return {"ok": True, "project_id": str(project_id)}


_PROJECT_ROLES: tuple[str, ...] = ("admin", "uploader", "downloader", "viewer")


async def _fill_my_roles(
    permissions: PermissionsService,
    user_subject: str,
    projects: list,
    *,
    is_system_admin: bool,
) -> dict[uuid.UUID, list[str]]:
    """每个 project 上 user 的有效 role list。

    系统 admin → 全 admin(超级权限)
    否则:1 次 list_objects/role(4 次总),N 个 project 走集合 lookup
    — O(1) FGA calls,避免 N×4 串行回路。
    """
    out: dict[uuid.UUID, list[str]] = {}
    if is_system_admin:
        for p in projects:
            out[p.id] = ["admin"]
        return out
    if not projects:
        return out

    role_lists = await asyncio.gather(*[
        permissions.list_objects(
            user_subject=user_subject, relation=role, object_type="project",
        )
        for role in _PROJECT_ROLES
    ])
    role_sets = {r: set(ids) for r, ids in zip(_PROJECT_ROLES, role_lists)}

    for p in projects:
        pid = str(p.id)
        out[p.id] = [r for r in _PROJECT_ROLES if pid in role_sets[r]]
    return out


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> ProjectOut:
    user_id = user.id
    project = await db.get(Project, project_id)
    # F6.4:已删除项目对所有人(含 system admin 直访)一律 404(深隐藏)
    if not project or project.deleted_at is not None:
        raise HTTPException(404, "project not found")

    if not is_system_admin and project.visibility != "public":
        allowed = await permissions.check(
            user_subject=user.subject,
            relation="can_view",
            object_type="project",
            object_id=str(project_id),
        )
        if not allowed:
            await audit.write(
                event_type="access_denied",
                actor_user_id=user_id,
                target_project_id=project_id,
                details={"action": "get_project", "reason": "openfga can_view false"},
                **ctx,
            )
            raise HTTPException(403, "no permission to view project")

    po = ProjectOut.model_validate(project)
    admins_by_pid = await _fill_project_admins(db, permissions, [project])
    po.admins = admins_by_pid.get(project.id, [])
    my_roles_by_pid = await _fill_my_roles(
        permissions, user.subject, [project], is_system_admin=is_system_admin,
    )
    po.my_roles = my_roles_by_pid.get(project.id, [])
    # is_pinned 回填(详情与列表同口径,消除「列表有值详情恒 False」;方案 §2.4.2)
    po.is_pinned = project.id in await _fill_pinned_ids(db, user.id, [project])
    return po


# ─── 项目置顶(user_project_pins,用户私有偏好;2026-10-28)────────────────────


async def _load_pinnable_project(
    db: AsyncSession,
    permissions: PermissionsService,
    user: CurrentUser,
    project_id: uuid.UUID,
    *,
    is_system_admin: bool,
) -> Project:
    """pin/unpin 两端点共同守门(同口径,方案 §2.3.3)。

    不存在 / 已逻辑删除(deleted_at 非空,对所有人含 system admin —— 与详情
    F6.4 深隐藏同款:软删时 FGA tuple 残留,仅按 can_view 判会让原成员对已删
    项目 pin 成功,等于把「已删除」变成可探测)/ 对当前用户不可见 → 404
    (统一 404 反探测,不给私有项目存在性 oracle;与详情端点不可见 403 的
    差异是有意更严)。is_system_admin 直过;否则 check(can_view) 或
    visibility='public';已归档放行(pin 行残留,恢复归档后置顶自动生效)。
    """
    project = await db.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        raise HTTPException(404, "project not found")
    if not is_system_admin and project.visibility != "public":
        allowed = await permissions.check(
            user_subject=user.subject,
            relation="can_view",
            object_type="project",
            object_id=str(project_id),
        )
        if not allowed:
            raise HTTPException(404, "project not found")
    return project


@router.post("/{project_id}/pin", status_code=204)
async def pin_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
) -> None:
    """置顶项目 — 204;幂等:已置顶再置顶仍 204(pg insert on_conflict_do_nothing,
    并发安全由复合主键兜底)。不记 audit_events(决策 D3)。"""
    await _load_pinnable_project(
        db,
        permissions,
        user,
        project_id,
        is_system_admin=is_system_admin,
    )
    await db.execute(
        pg_insert(UserProjectPin).values(user_id=user.id, project_id=project_id).on_conflict_do_nothing()
    )
    await db.commit()


@router.delete("/{project_id}/pin", status_code=204)
async def unpin_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
) -> None:
    """取消置顶 — 204;幂等:未置顶删除也 204(行不存在 = 目标态已达成)。
    守门同 pin;不记 audit_events(决策 D3)。"""
    await _load_pinnable_project(
        db,
        permissions,
        user,
        project_id,
        is_system_admin=is_system_admin,
    )
    await db.execute(
        delete(UserProjectPin).where(
            UserProjectPin.user_id == user.id,
            UserProjectPin.project_id == project_id,
        )
    )
    await db.commit()


# ─── project members CRUD (D iter4) ──────────────────────────────────────────
PROJECT_ROLES = ("admin", "uploader", "downloader", "viewer")


async def _enforce_project_admin(
    permissions: PermissionsService, audit: AuditService,
    user_id: uuid.UUID, user_subject: str, project_id: uuid.UUID, action: str, ctx: dict,
    *, is_system_admin: bool = False,
) -> None:
    if is_system_admin:
        return  # 系统 admin 直通,所有项目都可管理
    ok = await permissions.check(
        user_subject=user_subject, relation="can_admin",
        object_type="project", object_id=str(project_id),
    )
    if not ok:
        await audit.write(
            event_type="access_denied", actor_user_id=user_id,
            target_project_id=project_id,
            details={"action": action, "reason": "openfga can_admin false"},
            **ctx,
        )
        raise HTTPException(403, "no admin permission on this project")


@router.get("/{project_id}/members")
async def list_project_members(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> list[dict]:
    """project 成员列表 — D iter4 前端 ProjectMembersDrawer 用。

    返:[{subject, kind, subject_id, name, roles: [admin|viewer|downloader|uploader, ...]}]
    同一 subject 多 role 聚合。需 can_admin project。
    """
    user_id = user.id
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await _enforce_project_admin(
        permissions, audit, user_id, user.subject, project_id, "list_members", ctx,
        is_system_admin=is_system_admin,
    )

    # 翻页聚合 read(read_all_tuples,方案 §3.1 封装):OpenFGA read 单页有上限,
    # initial_grants 满额 + 默认模板直通后 50+ tuple 是现实场景,单页 read 会
    # 静默截断(成员列表丢人 / 丢补写角色)
    tuples = await permissions.read_all_tuples(
        object_type="project", object_id=str(project_id),
    )

    by_subject: dict[str, dict] = {}

    for t_user, t_rel, _t_obj in tuples:
        rel = t_rel
        if rel not in PROJECT_ROLES:
            continue
        subject = t_user
        kind, rest = subject.split(":", 1)
        sid = rest.rsplit("#", 1)[0]
        key = subject
        if key not in by_subject:
            by_subject[key] = {
                "subject": subject, "kind": kind, "subject_id": sid,
                "name": None, "roles": [],
            }
        by_subject[key]["roles"].append(rel)

    # 批量解析主体名称(user → users.name,group → groups.name;未命中走 id 兜底)
    names = await resolve_subject_names(db, list(by_subject.keys()))
    for m in by_subject.values():
        m["name"] = names[m["subject"]]["name"]

    members = list(by_subject.values())
    # 排序:admin 优先 → user 优先 → name
    role_rank = {"admin": 0, "uploader": 1, "downloader": 2, "viewer": 3}
    def rank(m: dict) -> tuple:
        top = min((role_rank.get(r, 9) for r in m["roles"]), default=9)
        kind_rank = 0 if m["kind"] == "user" else 1
        return (top, kind_rank, m["name"] or "")
    members.sort(key=rank)
    return members


@router.post("/{project_id}/members", status_code=204)
async def add_project_member(
    project_id: uuid.UUID,
    payload: dict,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> None:
    """加 project 成员。

    body: {
      user_id?: str | group_id?: str,  # 二选一(user_id = users.id UUID;#154:department 轴下线)
      role?: 'admin'|'viewer'|'downloader'|'uploader',   # 旧单角色(仍兼容)
      roles?: ['admin'|'viewer'|'downloader'|'uploader', ...]  # 一次授多角色
    }
    需 can_admin project。
    """
    user_id = user.id
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await _enforce_project_admin(
        permissions, audit, user_id, user.subject, project_id, "add_member", ctx,
        is_system_admin=is_system_admin,
    )

    # roles(多选,新)优先;旧单 role 字段继续兼容。
    # P2-1:先校验类型 —— 客户端误传字符串("admin")时 for 会按字符迭代,
    # 报出 ['a','d','m','i','n'] 这种费解文案,必须在语义校验前拦下。
    raw_roles = payload.get("roles")
    if raw_roles is not None and not isinstance(raw_roles, list):
        raise HTTPException(400, "roles 必须是数组")
    legacy_role = payload.get("role")
    raw_roles = raw_roles or ([legacy_role] if legacy_role else [])
    bad = [r for r in raw_roles if not isinstance(r, str) or r not in PROJECT_ROLES]
    if bad:
        raise HTTPException(400, f"role must be one of {PROJECT_ROLES}: got {bad}")
    if not raw_roles:
        raise HTTPException(400, "role(或 roles)必填")
    roles = [r for r in PROJECT_ROLES if r in set(raw_roles)]  # 去重 + 固定顺序

    provided = [
        ("user", payload.get("user_id")),
        ("group", payload.get("group_id")),
    ]
    chosen = [(k, v) for k, v in provided if v]
    if len(chosen) != 1:
        raise HTTPException(400, "must specify exactly one of user_id / group_id")
    subject_kind, subject_id = chosen[0]
    # 入口校验:user_id / group_id 必须是 UUID —— 封掉「任意字符串当 group 主体」
    # 的历史入口(存量 grp_editors 等);admin 允许 group(model v4: admin:
    # [user, group#member],fmt_subject('group', id) 天然合法),仅 department 不可达
    if not _is_uuid_str(str(subject_id)):
        raise HTTPException(400, f"{subject_kind}_id 必须是 UUID: got {subject_id!r}")

    # 存在性校验(与 create_project 的 initial_grants 前置校验同款语义):
    # 形状合法的随机 UUID 也会写出幽灵 tuple —— user 须存在且 is_active,
    # group 须存在,否则 400。
    subject_uuid = uuid.UUID(str(subject_id))
    if subject_kind == "user":
        from app.db.tables import User
        u = await db.get(User, subject_uuid)
        if u is None or not u.is_active:
            raise HTTPException(400, f"user_id 不存在或未启用:user {subject_id}")
    else:
        if await db.get(Group, subject_uuid) is None:
            raise HTTPException(400, f"group_id 不存在:group {subject_id}")

    from app.services.permissions import fmt_subject
    subject = fmt_subject(subject_kind, subject_id)  # type: ignore[arg-type]
    # 部分成功语义:重复(已存在)按幂等跳过;真错误中止 —— 此前角色已生效并留有
    # audit,客户端重试可幂等补齐(P2-2)。
    for role in roles:
        try:
            await permissions.add_project_subject(
                project_id=str(project_id), subject=subject, role=role,  # type: ignore[arg-type]
            )
        except Exception as e:
            # OpenFGA 重复 tuple —— 重复邀请 / 多角色部分重叠时终态已是管理员想要的,
            # 按幂等成功跳过;真错误继续抛(→ 500)
            if not is_already_exists_error(e):
                raise
            continue
        # 每个角色一条 audit:保持 project_member_added 单角色 detail 形状,
        # 下游按 event_type 过滤的查询不用改
        await audit.write(
            event_type="project_member_added",
            actor_user_id=user_id, target_project_id=project_id,
            details={"subject": subject, "role": role, "kind": subject_kind},
            **ctx,
        )


@router.delete("/{project_id}/members", status_code=204)
async def remove_project_member(
    project_id: uuid.UUID,
    subject: str = Query(..., description="完整 OpenFGA subject"),
    role: str = Query(..., pattern=r"^(admin|viewer|downloader|uploader)$"),
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> None:
    user_id = user.id
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await _enforce_project_admin(
        permissions, audit, user_id, user.subject, project_id, "remove_member", ctx,
        is_system_admin=is_system_admin,
    )

    # 入口形态校验:subject 必须形如 user:<uuid> 或 group:<uuid>#member。
    # 放行任意串的话,客户端漏 #member 后缀时下面投影匹配不到该 tuple
    # → 204 假成功 + audit 记了 removed 但真实 tuple 残留(§1.2 配套入口校验)
    s_kind, _, s_rest = subject.partition(":")
    if s_kind == "user":
        subject_ok = _is_uuid_str(s_rest)
    elif s_kind == "group":
        subject_ok = s_rest.endswith("#member") and _is_uuid_str(
            s_rest.removesuffix("#member")
        )
    else:
        subject_ok = False
    if not subject_ok:
        raise HTTPException(400, "subject 必须形如 user:<uuid> 或 group:<uuid>#member")

    # admin 不变量(#106):不允许 admin 撤自己的 admin;且撤销后项目必须仍有
    # 幸存 admin —— 按幸存 tuple 的 leaf 投影计数:read 一次项目 admin tuples →
    # 剔除本次要撤的 subject → 幸存 user: tuple 的 id 加上幸存 group:<gid>#member
    # tuple 经组 member tuple 展开的 user 成员 id,幸存集为空才 409。
    # 不用「当前 leaf 集合 - 被撤主体贡献集」减法:组成员同时持有直授 admin(或
    # 另一 admin 组)时,减法会把差集错算成空,把本应 204 的撤销错杀成 409。
    # leaf 数据源一律 FGA tuple,不用 DB group_memberships:用户停用会撤全部
    # FGA tuple 但 DB 组成员行保留,按 DB 展开会计入幽灵 admin。
    if role == "admin":
        if subject == user.subject:
            raise HTTPException(
                409,
                "不允许撤销自己的项目管理员角色;请先邀请其他管理员,再让对方撤销你",
            )
        from openfga_sdk.models import ReadRequestTupleKey
        resp = await permissions._client.read(
            ReadRequestTupleKey(object=f"project:{project_id}")  # type: ignore[no-untyped-call]
        )
        survivor_leafs: set[str] = set()
        for t in resp.tuples:
            if t.key.relation != "admin" or t.key.user == subject:
                continue  # 非 admin relation / 本次要撤的那条 tuple
            s = t.key.user
            if s.startswith("user:"):
                survivor_leafs.add(s.split(":", 1)[1])
            elif s.startswith("group:"):
                gid = s.split(":", 1)[1].rsplit("#", 1)[0]
                # 只展开一层 user: 型 member(嵌套组/department#member 全库无写入路径)
                for member_user, _rel, _obj in await permissions.list_group_member_tuples(gid):
                    survivor_leafs.add(member_user.split(":", 1)[1])
            else:
                # 未知 kind 幸存 tuple(v3 时代/脚本直写残留):不计入幸存集,记 log 排查
                log.warning(
                    "remove_project_member: survivor admin tuple of unknown kind,"
                    " project=%s subject=%s", project_id, s,
                )
        if not survivor_leafs:
            raise HTTPException(
                409,
                "项目至少需要保留 1 个管理员;请先邀请其他管理员,再撤销当前管理员",
            )

    try:
        await permissions.remove_project_subject(
            project_id=str(project_id), subject=subject, role=role,  # type: ignore[arg-type]
        )
    except Exception as e:
        # stale 重复撤销(§1.2):被撤 subject 本就无该角色 tuple → 幂等 no-op,
        # 直接 204,不写 audit(没真删不该记 removed,与 add 侧「仅真正写入的
        # 记 audit」对称);其他异常(网络 / 5xx)照旧上抛 → 500
        if not is_not_exists_error(e):
            raise
        return

    await audit.write(
        event_type="project_member_removed",
        actor_user_id=user_id, target_project_id=project_id,
        details={"subject": subject, "role": role},
        **ctx,
    )


# ─── project 授权总览 + 撤回 (#138) ───────────────────────────────────────────
# 哪些 relation 可从本入口撤回(与 grant_overview 白名单对齐)
_GRANT_REVOKE_RELATIONS: dict[str, set[str]] = {
    "project": {"explicit_downloader"},
    "folder": {"explicit_viewer", "explicit_downloader", "explicit_uploader"},
    "sensitive_folder": {
        "invited_viewer", "invited_downloader",
        "explicit_invited_viewer", "explicit_invited_downloader",
    },
}


@router.get("/{project_id}/grants")
async def list_project_grants_endpoint(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> list[dict]:
    """项目级授权总览(#138)— admin 运维入口。

    聚合 project + 项目下所有 folder / sensitive_folder 的 explicit / invited grant
    (临时带到期时间 + 永久),供 admin 查看"谁有授权"并撤回。
    members section 已显项目直接角色成员,本接口只列通过授权/邀请获得的 grant。
    asset 级临时下载不在此总览(数量级 + 维度)。需 can_admin project。
    返:[{subject, kind, subject_id, name, object_type, object_id, object_name,
         relation, level, permanent, expires_at?}]
    """
    user_id = user.id
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await _enforce_project_admin(
        permissions, audit, user_id, user.subject, project_id, "list_grants", ctx,
        is_system_admin=is_system_admin,
    )
    from app.services.grant_overview import list_project_grants
    return await list_project_grants(db, permissions, project_id)


@router.delete("/{project_id}/grants", status_code=204)
async def revoke_project_grant(
    project_id: uuid.UUID,
    object_type: str = Query(..., pattern=r"^(project|folder|sensitive_folder)$"),
    object_id: uuid.UUID = Query(..., description="grant 所在 object 的 id"),
    subject: str = Query(..., description="完整 OpenFGA subject"),
    relation: str = Query(..., description="grant relation,须在该 object_type 可撤回白名单内"),
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict = Depends(get_request_context),
) -> None:
    """撤回一条授权 grant(#138)。四元组 (object_type, object_id, subject, relation)
    与 list_project_grants 输出对齐;校验 object 属于本 project 防跨项目撤回。"""
    user_id = user.id
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await _enforce_project_admin(
        permissions, audit, user_id, user.subject, project_id, "revoke_grant", ctx,
        is_system_admin=is_system_admin,
    )

    if relation not in _GRANT_REVOKE_RELATIONS.get(object_type, set()):
        raise HTTPException(400, f"relation {relation!r} 不可对 {object_type} 撤回")

    # object 归属校验:必须属于本 project(防 admin 撤别项目的 grant)
    oid = str(object_id)
    if object_type == "project":
        if object_id != project_id:
            raise HTTPException(400, "object_id 与 project_id 不一致")
    else:
        from app.db.tables import Folder as _Folder
        f = await db.get(_Folder, object_id)
        if f is None or f.project_id != project_id:
            raise HTTPException(404, "folder 不属于本项目")
        if object_type == "sensitive_folder" and not f.is_sensitive:
            raise HTTPException(400, "该 folder 不是 sensitive_folder")
        if object_type == "folder" and f.is_sensitive:
            raise HTTPException(400, "该 folder 是 sensitive_folder")

    # 分发到对应 revoke 方法。陈旧 UI 撤一条已自然过期/已被撤的 grant → 返 404 而非 500
    try:
        if object_type == "project":
            if not subject.startswith("user:"):
                raise HTTPException(400, "project 级授权 subject 只能是 user")
            await permissions.revoke_explicit_download(
                user_id=subject.split(":", 1)[1], object_type="project", object_id=oid,
            )
        elif object_type == "folder":
            await permissions.revoke_folder_explicit_subject(
                folder_id=oid, subject=subject, kind=relation,  # type: ignore[arg-type]
            )
        else:  # sensitive_folder
            level = "downloader" if relation.endswith("downloader") else "viewer"
            permanent = relation.startswith("invited_")
            await permissions.revoke_sensitive_folder_invite(
                sensitive_folder_id=oid, subject=subject,
                level=level, permanent=permanent,  # type: ignore[arg-type]
            )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        if "not found" in str(e).lower() or "tuple" in str(e).lower():
            raise HTTPException(404, "该授权不存在或已撤回") from e
        raise

    await audit.write(
        event_type="grant_revoked",
        actor_user_id=user_id, target_project_id=project_id,
        details={
            "object_type": object_type, "object_id": oid,
            "subject": subject, "relation": relation,
        },
        **ctx,
    )


# ─── 项目重复文件检测与清理(2026-12-24 方案 §5.5/§5.6;scan 异步作业化 §4.2)────
#
# 与上面 CRUD 段隔离:业务流在 services/duplicate_cleanup.py,本段只做守门、
# 锁辅助(仅 clean 用;scan 的锁由 ms-worker job 持有)与契约映射。
# 数据类名与服务层数据类同名(如 DuplicateAssetItem),
# 故服务模块走 namespace import(duplicate_cleanup / duplicate_models)。


class DuplicateAssetItem(BaseModel):
    """重复组内单文件明细(前端 types.ts DuplicateAssetItem 逐字对齐)。"""

    model_config = ConfigDict(from_attributes=True)  # 从 duplicate_models dataclass 直读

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


class DuplicateGroupOut(BaseModel):
    """单个重复组(keep 恒为组内 created_at ASC, id ASC 最早一张)。"""

    model_config = ConfigDict(from_attributes=True)

    content_hash: str
    size_bytes: int
    keep: DuplicateAssetItem
    remove: list[DuplicateAssetItem]
    merged_labels: list[str]
    reclaimable_bytes: int


class DuplicateFailedItemOut(BaseModel):
    """failed_assets / skipped / failed 统一形状(前端逐字契约,与 service 数据类同构)。"""

    model_config = ConfigDict(from_attributes=True)

    asset_id: str
    filename: str
    reason: str


class DuplicateScanOut(BaseModel):
    """检测响应(hashed_now_count = 本次懒计算并回写 content_hash 缓存的文件数)。"""

    model_config = ConfigDict(from_attributes=True)

    project_id: uuid.UUID
    total_active_files: int
    candidate_files: int
    hashed_now_count: int
    duplicate_group_count: int
    duplicate_file_count: int
    reclaimable_bytes: int
    groups: list[DuplicateGroupOut]
    failed_assets: list[DuplicateFailedItemOut]


class DuplicateScanStartOut(BaseModel):
    """检测入队响应(job_id 供前端轮询 GET /duplicates/scan/status/{job_id})。"""

    job_id: str


class DuplicateScanProgress(BaseModel):
    """检测作业实时进度(worker 节流回写 Redis)。"""

    hashed: int
    total: int


class DuplicateScanStatusOut(BaseModel):
    """检测作业状态(透传 Redis ms:dup_scan:{job_id};键缺失/过期 → not_found)。"""

    state: Literal["running", "done", "failed", "not_found"]
    progress: DuplicateScanProgress | None = None
    result: DuplicateScanOut | None = None
    error: str | None = None


class DuplicateCleanGroupIn(BaseModel):
    """清理入参单组(keep/remove 须同 content_hash 且 keep 为组内最早,后端重校验)。"""

    keep_asset_id: uuid.UUID
    remove_asset_ids: list[uuid.UUID]
    content_hash: str


class DuplicateCleanIn(BaseModel):
    """清理请求体(总待删数有防御上限,防单请求超长超时)。"""

    groups: list[DuplicateCleanGroupIn]


class DuplicateCleanOut(BaseModel):
    """清理响应(skipped/failed 明细与 scan.failed_assets 同形)。"""

    model_config = ConfigDict(from_attributes=True)

    deleted_count: int
    reclaimed_bytes: int
    merged_group_count: int
    skipped: list[DuplicateFailedItemOut]
    failed: list[DuplicateFailedItemOut]


# 防重入锁(§5.6):同项目 clean 路由与 ms-worker 的 scan job 共用一把
# (scan 已异步作业化,锁持方从路由改入 job;键 ms:dup_lock:{project_id} 不变),
# 防并发双份 HDD 哈希或清理竞态;
# SET NX EX 300 + token 比对再删;redis 缺失/异常降级放行不阻断业务
# (subscription_notify.py:110-113 同口径)
_DUP_LOCK_TTL_SECONDS = 300
# 全角逗号为方案 §5.6 钉死 409 文案(前端 ProjectDuplicatesModal CONFLICT_TIP 同字面量)
_DUP_LOCK_CONFLICT = "该项目正在执行重复文件检测或清理，请稍候"  # noqa: RUF001
# 单次清理待删文件防御上限(§5.6,防单请求超长超时)
_DUP_CLEAN_MAX_REMOVES = 500


def _dup_lock_key(project_id: uuid.UUID) -> str:
    return f"ms:dup_lock:{project_id}"


async def _acquire_dup_lock(
    redis: Redis[Any] | None, project_id: uuid.UUID,
) -> str | None:
    """抢项目级锁:返回释放用 token(降级放行时为未落库 token,释放自然 no-op);
    None = 他人持锁 → 调用方 409。"""
    token = uuid.uuid4().hex
    if redis is None:
        return token
    try:
        acquired = await redis.set(
            _dup_lock_key(project_id), token, nx=True, ex=_DUP_LOCK_TTL_SECONDS,
        )
    except Exception as e:
        log.warning("dup lock acquire redis fail (degrade=proceed) project=%s: %s",
                    project_id, e)
        return token
    return token if acquired else None


async def _release_dup_lock(redis: Redis[Any] | None, project_id: uuid.UUID, token: str) -> None:
    """GET == token 才 DEL(防误删他人锁;TTL 兜底进程崩溃残留键)。"""
    if redis is None:
        return
    try:
        key = _dup_lock_key(project_id)
        if await redis.get(key) == token:
            await redis.delete(key)
    except Exception as e:
        log.warning("dup lock release redis fail project=%s: %s", project_id, e)


async def _load_duplicate_cleanable_project(
    db: AsyncSession,
    permissions: PermissionsService,
    audit: AuditService,
    user: CurrentUser,
    project_id: uuid.UUID,
    *,
    is_system_admin: bool,
    ctx: dict[str, Any],
) -> None:
    """duplicates scan/status/clean 三端点共同守门(同口径,照 get_project 先例):

    存在且未删(已删对所有人 404 深隐藏,F6.4)→ can_view(系统 admin 直通,
    public 项目免 check)→ 非系统 admin 还须持组织级 duplicate_cleaner 组开关
    (§5.5;开关半边由 org.user_is_org_duplicate_cleaner 解析 default org)。
    """
    project = await db.get(Project, project_id)
    if not project or project.deleted_at is not None:
        raise HTTPException(404, "project not found")

    if not is_system_admin and project.visibility != "public":
        allowed = await permissions.check(
            user_subject=user.subject,
            relation="can_view",
            object_type="project",
            object_id=str(project_id),
        )
        if not allowed:
            await audit.write(
                event_type="access_denied",
                actor_user_id=user.id,
                target_project_id=project_id,
                details={"action": "project_duplicates", "reason": "openfga can_view false"},
                **ctx,
            )
            raise HTTPException(403, "no permission to view project")

    if not is_system_admin and not await user_is_org_duplicate_cleaner(
        permissions, db, user_id=str(user.id),
    ):
        await audit.write(
            event_type="access_denied",
            actor_user_id=user.id,
            target_project_id=project_id,
            details={"action": "project_duplicates", "reason": "duplicate_cleaner false"},
            **ctx,
        )
        raise HTTPException(403, "no permission to clean project duplicates")


@router.post("/{project_id}/duplicates/scan", response_model=DuplicateScanStartOut)
async def scan_project_duplicates(
    project_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict[str, Any] = Depends(get_request_context),
) -> DuplicateScanStartOut:
    """入队异步检测作业(ms-worker arq job run_duplicate_scan_job,方案 §4.2.1):
    哈希计算与防重入锁 ms:dup_lock:{id} 均在 job 内,本端点亚秒返回 job_id
    供前端轮询 GET /duplicates/scan/status/{job_id}。
    入队成功即写占位 running 状态键 ms:dup_scan:{job_id}(与 worker 初始值
    同形,P0-1 启动竞态):worker 被 arq 拉起(poll_delay 0.5s)+抢锁首写之前
    有窗口,不占位则前端首轮轮询撞 not_found 误报「已过期」并停轮询;
    redis 缺失/写失败静默降级(redis 异常不阻断入队,同路由降级口径)。"""
    await _load_duplicate_cleanable_project(
        db, permissions, audit, user, project_id,
        is_system_admin=is_system_admin, ctx=ctx,
    )

    arq_pool = getattr(request.app.state, "arq_pool", None)
    if arq_pool is None:
        raise HTTPException(503, "后台任务队列不可用")
    try:
        job = await arq_pool.enqueue_job(
            "run_duplicate_scan_job",
            project_id=str(project_id),
            is_system_admin=is_system_admin,
            actor_user_id=str(user.id),
        )
    except Exception as e:
        log.warning("dup scan enqueue fail project=%s: %s", project_id, e)
        raise HTTPException(503, "后台任务队列不可用") from e
    if job is None:
        raise HTTPException(503, "后台任务队列不可用")

    # 占位 running 键(P0-1 启动竞态):值形状与 worker 初始 running 完全一致
    # (§4.1),worker 起跑后原样覆盖为真实进度;best-effort,失败不回滚入队
    redis: Redis[Any] | None = getattr(request.app.state, "redis", None)
    if redis is not None:
        try:
            await redis.set(
                f"ms:dup_scan:{job.job_id}",
                json.dumps({"state": "running", "progress": {"hashed": 0, "total": 0}}),
                ex=3600,
            )
        except Exception as e:
            log.warning("dup scan placeholder write fail job=%s: %s", job.job_id, e)

    return DuplicateScanStartOut(job_id=job.job_id)


@router.get(
    "/{project_id}/duplicates/scan/status/{job_id}",
    response_model=DuplicateScanStatusOut,
)
async def get_duplicate_scan_status(
    project_id: uuid.UUID,
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict[str, Any] = Depends(get_request_context),
) -> DuplicateScanStatusOut:
    """轮询检测作业状态(方案 §4.2.2):读 Redis `ms:dup_scan:{job_id}` 透传
    running/done/failed 的进度与结果;键缺失/TTL 过期(3600s)→ not_found。
    降级分流(P2-3):redis 读异常(瞬时故障,作业可能仍在跑)同按 not_found
    返回,前端 15s 宽限期继续轮询等自愈;仅键存在但 JSON/字段损坏 →
    failed("状态损坏")。"""
    await _load_duplicate_cleanable_project(
        db, permissions, audit, user, project_id,
        is_system_admin=is_system_admin, ctx=ctx,
    )

    redis: Redis[Any] | None = getattr(request.app.state, "redis", None)
    if redis is None:
        return DuplicateScanStatusOut(state="not_found")
    # 读键单独一个 try(P2-3):redis I/O 异常 ≠ 状态损坏,按 not_found 宽限轮询
    try:
        raw = await redis.get(f"ms:dup_scan:{job_id}")
    except Exception as e:
        log.warning("dup scan status redis fail job=%s: %s", job_id, e)
        return DuplicateScanStatusOut(state="not_found")
    if raw is None:
        return DuplicateScanStatusOut(state="not_found")
    # 解析映射单独一个 try:键在但 JSON/字段校验坏 → failed("状态损坏")
    try:
        data = json.loads(raw)
        state = str(data.get("state") or "")
        if state not in ("running", "done", "failed"):
            return DuplicateScanStatusOut(state="failed", error="状态损坏")
        progress: DuplicateScanProgress | None = None
        if isinstance(data.get("progress"), dict):
            progress = DuplicateScanProgress.model_validate(data["progress"])
        result: DuplicateScanOut | None = None
        if data.get("result") is not None:
            result = DuplicateScanOut.model_validate(data["result"])
        return DuplicateScanStatusOut(
            state=state, progress=progress, result=result, error=data.get("error"),
        )
    except Exception as e:
        log.warning("dup scan status decode fail job=%s: %s", job_id, e)
        return DuplicateScanStatusOut(state="failed", error="状态损坏")


@router.post("/{project_id}/duplicates/clean", response_model=DuplicateCleanOut)
async def clean_project_duplicates(
    project_id: uuid.UUID,
    payload: DuplicateCleanIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    permissions: PermissionsService = Depends(get_permissions),
    presign: PresignService = Depends(get_presign),
    audit: AuditService = Depends(get_audit),
    user: CurrentUser = Depends(get_current_user),
    is_system_admin: bool = Depends(get_is_system_admin),
    ctx: dict[str, Any] = Depends(get_request_context),
) -> DuplicateCleanOut:
    """清理项目重复文件(方案 §5.6):逐组后端重校验(归属/敏感/哈希/最早)→
    先合并 user_labels → 逐个物理删除(不可恢复,不进回收站)。"""
    await _load_duplicate_cleanable_project(
        db, permissions, audit, user, project_id,
        is_system_admin=is_system_admin, ctx=ctx,
    )

    if not payload.groups:
        raise HTTPException(400, "groups 不能为空")
    for group in payload.groups:
        if not group.remove_asset_ids:
            raise HTTPException(400, "每组 remove_asset_ids 不能为空")
    total_removes = sum(len(g.remove_asset_ids) for g in payload.groups)
    if total_removes > _DUP_CLEAN_MAX_REMOVES:
        raise HTTPException(400, "单次最多清理 500 个文件")

    redis: Redis[Any] | None = getattr(request.app.state, "redis", None)
    token = await _acquire_dup_lock(redis, project_id)
    if token is None:
        raise HTTPException(409, _DUP_LOCK_CONFLICT)
    try:
        result = await duplicate_cleanup.clean_project_duplicates(
            db, permissions, presign, audit,
            project_id=project_id,
            groups=[
                duplicate_models.DuplicateCleanGroupIn(
                    keep_asset_id=g.keep_asset_id,
                    remove_asset_ids=list(g.remove_asset_ids),
                    content_hash=g.content_hash,
                )
                for g in payload.groups
            ],
            actor_user_id=user.id,
            is_system_admin=is_system_admin,
            ctx=ctx,
        )
    finally:
        await _release_dup_lock(redis, project_id, token)

    return DuplicateCleanOut.model_validate(result)
