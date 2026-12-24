"""directory router — 本地用户/组管理后台(ADR-0007 / issue #150)。

组管理全族 + 用户 unlock 仅 system admin(require_system_admin);用户模块
七端点(list / create / detail / PATCH / disable / enable / reset-password)
自 user-delegation 放宽为登录用户 + services/user_module_access.resolve 判定
(2026-11-15 §5.1 先放宽四端点;2026-11-16 §13 增 PATCH/停启用):系统 admin
直通,被授权组成员可看/建/重置/编辑/停启用自己创建的用户(编辑 group_ids 须
⊆ 授权目标组;enable 与 disable 对称开放,D10;unlock 仍 admin-only,D12)。
成员变更复用 permissions.add_user_to_group / remove_user_from_group 直接同步
OpenFGA tuple(不再经过飞书通讯录)。

endpoints:
  GET    /api/v1/admin/directory/users                      — 用户列表(分页 {items,total,limit,offset};+ q / is_active 筛选;login_locked[W1,仅 user 维度]仅作响应回显,非筛选参数;非 admin 只见 created_by=自己,F6)
  POST   /api/v1/admin/directory/users                      — 创建用户(临时密码 + 可选 group_ids 同时入组;建号主体在 services/user_provisioning;非 admin group_ids 须 ⊆ 授权目标组,F7)
  GET    /api/v1/admin/directory/users/claimable            — 认领成员模糊搜索(member-claim §4.1.4;q=登录名/姓名,limit≤50;逐条 claim_status 三态;ineligible 不回显创建人,D7;⚠ 声明须在 /users/{user_id} 之前,陷阱 4)
  POST   /api/v1/admin/directory/users/{id}/claim           — 认领成员(created_by → 当前用户;FOR UPDATE 行锁防并发抢占,陷阱 5;ineligible 403 / already_claimed 409 含最新创建人;审计 user_claimed,F8)
  GET    /api/v1/admin/directory/users/{id}                 — 用户详情(基础字段 + 所属组 ids/names 同序;非 admin 仅自建用户,F10)
  PATCH  /api/v1/admin/directory/users/{id}                 — 编辑用户(name/email/group_ids 全量同步,D3;非 admin 仅自建用户且 group_ids ⊆ 授权目标组,§13;created_by 仅系统管理员可改,F7/D5/D6)
  POST   /api/v1/admin/directory/users/{id}/disable         — 禁用 = revoke_user_completely + is_active=false + audit(非 admin 仅自建用户,§13)
  POST   /api/v1/admin/directory/users/{id}/enable          — 启用(恢复 org 成员 tuple;非 admin 仅自建用户,§13/D10)
  POST   /api/v1/admin/directory/users/{id}/reset-password  — 重置密码(新临时密码;顺带清登录锁 W1;非 admin 仅自建用户,F9)
  POST   /api/v1/admin/directory/users/{id}/unlock          — 重置登录锁定(user 维度 + 审计反查 IP 连带清,W1;仍仅 admin)
  GET    /api/v1/admin/directory/groups                     — 组列表(+ q / limit / offset;creator/deleter/delete-files/folder-template/artist-account + 统计父/子 flag + 用户模块授权目标组读回)
  POST   /api/v1/admin/directory/groups                     — 创建组(可置 can_create_project / can_delete_project / can_delete_files / can_manage_folder_templates / can_create_artist_account / can_view_stats / can_view_usage_stats / can_view_upload_stats / user_create_group_ids)
  PATCH  /api/v1/admin/directory/groups/{id}                — 改组名 / 描述 / can_create_project / can_delete_project / can_delete_files / can_manage_folder_templates / can_create_artist_account / can_view_stats / can_view_usage_stats / can_view_upload_stats(tri-state)/ user_create_group_ids(None=不动 / list=全量替换 / []=撤销)
  DELETE /api/v1/admin/directory/groups/{id}                — 删组(成员关系一并清;user_create_grants 靠 FK CASCADE 级联)
  GET    /api/v1/admin/directory/groups/{id}/members        — 组内成员列表
  POST   /api/v1/admin/directory/groups/{id}/members        — 加成员(写 group_memberships + group#member tuple)
  DELETE /api/v1/admin/directory/groups/{id}/members/{user_id} — 移除成员
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from openfga_sdk.client.models import ClientTuple, ClientWriteRequest
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.session import get_db
from app.db.tables import AuditEvent, Group, GroupMembership, User, UserCreateGrant
from app.deps import (
    CurrentUser,
    get_audit,
    get_current_user,
    get_local_auth,
    get_permissions,
    get_request_context,
    require_system_admin,
)
from app.models import (
    ClaimableUserItem,
    ClaimableUsersOut,
    DirectoryUserDetailOut,
    DirectoryUserOut,
    DirectoryUsersPageOut,
    UserCreateIn,
    UserUpdateIn,
)
from app.services.audit import AuditService
from app.services.local_auth import LocalAuthService
from app.services.org import get_default_organization
from app.services.passwords import generate_temp_password, hash_password
from app.services.permissions import (
    PermissionsService,
    fmt_subject,
    is_already_exists_error,
)
from app.services.tokens import revoke_user_tokens
from app.services.user_module_access import (
    evaluate_claim_status,
    resolve_claimable_creator_ids,
    resolve_user_module_access,
)
from app.services.user_provisioning import add_user_to_group_audited, provision_local_user
from app.settings import get_settings

log = logging.getLogger(__name__)
router = APIRouter()


# ─── users ────────────────────────────────────────────────────────────────────
# DirectoryUserOut / UserCreateIn / UserUpdateIn / DirectoryUserDetailOut /
# DirectoryUsersPageOut 集中定义在 app/models(B2);这里只留路由私有包装。
class UserCreateOut(DirectoryUserOut):
    temporary_password: str  # 只回显这一次,不落 audit / log


class UserResetPasswordOut(BaseModel):
    temporary_password: str


# ─── 组成员双写共享助手(F3 建用户入组 / F4 编辑用户同步,与组员接口完全一致)──────
# 加成员侧已平移为公共服务 services/user_provisioning.add_user_to_group_audited
# (艺人账号内嵌方案 B4,逻辑逐行不变;ip/ua 取法 ctx 化)—— 本文件三调用点改
# import,端点机械补 ctx: dict = Depends(get_request_context) 注入。
# _remove_membership 不在平移范围(方案 B4:remove 侧未平移,勿对称统一),
# 保持 request: Request 形态原地不动。
async def _remove_membership(
    *,
    db: AsyncSession,
    permissions: PermissionsService,
    audit: AuditService,
    request: Request,
    actor_user_id: uuid.UUID,
    group: Group,
    user: User,
) -> None:
    """移除成员双写 + 审计:删 group_memberships 行提交,再删 group#member tuple。

    与 DELETE groups/{id}/members/{user_id} 的写入段完全一致。
    """
    await db.execute(
        delete(GroupMembership).where(
            GroupMembership.group_id == group.id,
            GroupMembership.user_id == user.id,
        )
    )
    await db.commit()
    await permissions.remove_user_from_group(group_id=str(group.id), user_id=str(user.id))
    await audit.write(
        event_type="group_member_removed",
        actor_user_id=actor_user_id,
        details={"group_id": str(group.id), "group_name": group.name,
                 "user_id": str(user.id), "username": user.username},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


async def _load_groups_for_ids(
    db: AsyncSession, group_ids: list[uuid.UUID],
) -> tuple[list[uuid.UUID], dict[uuid.UUID, Group]]:
    """去重保序展开组 id;超 50(D9)或任一不存在 → 422 invalid_group_ids。

    F3.3/F4.3 原子性前置:调用方必须在任何落库前先走本校验。条数上限放
    路由层而非 Pydantic max_length —— 契约要求超限 422 detail 含
    invalid_group_ids,Pydantic 校验错误文案不带该标识。
    """
    want_ids = list(dict.fromkeys(group_ids))
    if len(want_ids) > 50:
        raise HTTPException(
            422, f"invalid_group_ids:group_ids 超上限 50(实际 {len(want_ids)})",
        )
    res = await db.execute(select(Group).where(Group.id.in_(want_ids)))
    found = {g.id: g for g in res.scalars().all()}
    invalid = [gid for gid in want_ids if gid not in found]
    if invalid:
        raise HTTPException(422, f"invalid_group_ids:{','.join(str(g) for g in invalid)}")
    return want_ids, found


@router.get("/users", response_model=DirectoryUsersPageOut)
async def list_directory_users(
    q: str = Query("", description="username / name / email 模糊"),
    is_active: bool | None = Query(None),
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008  FastAPI DI,repo 全量同款
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
) -> DirectoryUsersPageOut:
    """用户列表分页(F5/D4/D5):total=同条件(q/is_active)count,不含 limit/offset。

    W1:当页用户批量回显 login_locked(pipeline 一次往返 MGET 三形态锁 key;
    **只反映 user 维度**,IP 维度命中时登录照样 429 但不在此显示)。
    用户模块放宽(user-delegation §5.1):非 granted 403;非 admin 追加
    created_by=自己 过滤(count 与列表同 conds,total 同步,F6)。
    """
    _ = user.id
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    term = q.strip()
    conds = []
    if term:
        like = f"%{term}%"
        conds.append(or_(
            User.username.ilike(like),
            User.name.ilike(like),
            User.email.ilike(like),
        ))
    if is_active is not None:
        conds.append(User.is_active.is_(is_active))
    if not access.is_system_admin:
        # F6 数据权限:非 admin 只看自己创建的(total 同口径)
        conds.append(User.created_by == user.id)
    count_stmt = select(func.count()).select_from(User)
    stmt = select(User)
    if conds:
        count_stmt = count_stmt.where(*conds)
        stmt = stmt.where(*conds)
    total = (await db.execute(count_stmt)).scalar_one()
    stmt = stmt.order_by(User.created_at.desc()).limit(limit).offset(offset)
    res = await db.execute(stmt)
    users = list(res.scalars().all())
    locked_map = await local_auth.users_login_locked(users)
    # F2 创建人批量回显:一次 join(users 别名)取 created_by 姓名,勿 N+1;
    # created_by 无对应行(创建人被删 SET NULL)→ None,前端显示「—」
    creator = aliased(User)
    creator_ids = {u.created_by for u in users if u.created_by is not None}
    creator_names: dict[uuid.UUID, str] = {}
    if creator_ids:
        c_res = await db.execute(
            select(creator.id, creator.name).where(creator.id.in_(creator_ids))
        )
        creator_names = {cid: cname for cid, cname in c_res.all()}
    return DirectoryUsersPageOut(
        items=[
            DirectoryUserOut(
                id=u.id, username=u.username, name=u.name, email=u.email,
                is_active=u.is_active, must_change_password=u.must_change_password,
                created_at=u.created_at, resigned_at=u.resigned_at,
                login_locked=locked_map.get(u.id, False),
                created_by=u.created_by,
                created_by_name=(
                    creator_names.get(u.created_by) if u.created_by is not None else None
                ),
                phone=u.phone,
            )
            for u in users
        ],
        total=total, limit=limit, offset=offset,
    )


@router.post("/users", response_model=UserCreateOut, status_code=201)
async def create_directory_user(
    payload: UserCreateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
    ctx: dict = Depends(get_request_context),  # type: ignore[type-arg]  # noqa: B008  FastAPI DI,repo 全量同款
) -> UserCreateOut:
    """创建本地用户:生成临时密码 + must_change_password=true(P1 首登强制改密)。

    临时密码只在响应里回显一次,不写 audit / log。
    F3:group_ids 先全量校验(任一无效 422,用户不创建,F3.3 原子),创建成功后
    逐组走与 POST groups/{id}/members 完全一致的双写 + 审计(source=user_create)。
    薄壳化(艺人账号内嵌方案 B7):建号/入组/审计主体逻辑在
    services/user_provisioning.provision_local_user;壳内先保留原重名预检(409,
    保序 —— 重名 409 优先于组校验 422 的现状顺序不变),再加载组,再调服务。
    admin 链路 source="admin_create" 落 user_created;membership_source 取默认
    "user_create",入组审计 source 原值不变。除 user_created 增补 source 键与
    lower 预检修复(case 变体从 201 变 409,方案 §4.1 阶段 3)外行为与错误码
    零变化;壳内预检与 provision 内部预检双查无害(竞态兜底)。
    用户模块放宽(user-delegation §5.1):非 granted 403;非 admin 的 group_ids
    须 ⊆ 授权目标组(越权组 422,与不存在组同 invalid_group_ids marker、消息
    注明成因区分,F7);非 admin 链路 source="delegated_create"(仅审计区分,
    行为无差);created_by 统一在 provision 内落 actor(F8)。
    """
    _ = request, user.id
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    # 壳内前置预检:lower 匹配 + limit(1)+first(与登录口径/服务内预检同款;
    # 勿 scalar_one_or_none —— 存量 evan/Evan 大小写共存对会 MultipleResultsFound 500)
    dup = (
        await db.execute(
            select(User)
            .where(func.lower(User.username) == payload.username.lower())
            .limit(1)
        )
    ).first()
    if dup is not None:
        raise HTTPException(409, f"登录名已存在:{payload.username}")

    # F3.3 原子性:用户落库前先全量校验组存在(组加载留在路由层,方案 B4)
    want_ids, groups = await _load_groups_for_ids(db, payload.group_ids)
    # F7:非 admin 建号 group_ids ⊆ 授权目标组;越权组 422 与不存在组同款
    # invalid_group_ids marker(括注成因),空组可建(方案 D3)
    if not access.is_system_admin:
        unallowed = [gid for gid in want_ids if gid not in access.allowed_group_ids]
        if unallowed:
            raise HTTPException(
                422,
                f"invalid_group_ids:{','.join(str(g) for g in unallowed)}"
                "(无权限使用的用户组)",
            )

    new_user, temp_pw = await provision_local_user(
        db, permissions, audit,
        username=payload.username,
        name=payload.name,
        email=payload.email,
        groups=[groups[gid] for gid in want_ids],
        actor_user_id=user.id,
        ctx=ctx,
        source="admin_create" if access.is_system_admin else "delegated_create",
    )
    return UserCreateOut(
        id=new_user.id, username=new_user.username, name=new_user.name,
        email=new_user.email, is_active=True, must_change_password=True,
        created_at=new_user.created_at, resigned_at=None,
        # W1:真实态单查(新号一般未锁,但 name 形态 key 跨同名用户共享,可能带出)
        login_locked=(await local_auth.users_login_locked([new_user]))[new_user.id],
        created_by=new_user.created_by,
        created_by_name=user.name,
        # 自动绑定结果随响应回(命中=归一化号,冲突跳过=null)
        phone=new_user.phone,
        temporary_password=temp_pw,
    )


# ─── 成员认领(member-claim 方案 §4.1.4,F1-F6)────────────────────────────────
# ⚠ 路由声明顺序:/users/claimable 是字面量路径,必须声明在 /users/{user_id}
# 之前,否则 FastAPI 把 "claimable" 当 user_id:UUID 解析 → 422(方案 §2.2 陷阱 4)。
@router.get("/users/claimable", response_model=ClaimableUsersOut)
async def search_claimable_users(
    q: str = Query(..., min_length=1, max_length=64,
                   description="登录名或姓名模糊关键词(strip 后不能为空)"),
    limit: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),  # noqa: B008  FastAPI DI,repo 全量同款
    user: CurrentUser = Depends(get_current_user),  # noqa: B008  FastAPI DI,repo 全量同款
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008  FastAPI DI,repo 全量同款
) -> ClaimableUsersOut:
    """认领成员模糊搜索(F2;守门=既有用户模块弱门,F1)。

    - 仅搜 username / name(ilike,不搜 email/phone,F2);空关键词(strip 后)
      422;排序 is_active.desc → name.asc → id.asc,取前 limit 条,total=同条件
      全量计数(前端提示「结果过多请精确关键词」);is_active 不过滤(D3:停用
      账号照常展示与可认领)。
    - 批量组装无 N+1:命中用户的组名/组 id(1 查)、创建人姓名(1 查)、系统
      管理员集合(1 次 OpenFGA ListUsers,勿逐条 is_org_admin N 次 check)、
      可认领创建人池(1 查);逐条 evaluate_claim_status —— 与 POST /claim
      写接口共用同一判定,防读写口径漂移(方案 §4.1.2)。
    - created_by_name 回显防窥探(D7):already_claimed → 回显;claimable → 仅
      调用方为系统 admin 时回显;ineligible → 一律 None。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    term = q.strip()
    if not term:
        raise HTTPException(422, "请输入登录名或姓名")
    like = f"%{term}%"
    conds = [or_(User.username.ilike(like), User.name.ilike(like))]
    total = (
        await db.execute(select(func.count()).select_from(User).where(*conds))
    ).scalar_one()
    res = await db.execute(
        select(User)
        .where(*conds)
        .order_by(User.is_active.desc(), User.name.asc(), User.id.asc())
        .limit(limit)
    )
    users = list(res.scalars().all())
    if not users:
        return ClaimableUsersOut(items=[], total=total)
    user_ids = [u.id for u in users]
    # 组名 + 组 id 一次 join 查回(group_names 按组名排序,便于组长识别)
    gm_res = await db.execute(
        select(GroupMembership.user_id, GroupMembership.group_id, Group.name)
        .join(Group, Group.id == GroupMembership.group_id)
        .where(GroupMembership.user_id.in_(user_ids))
        .order_by(Group.name)
    )
    group_ids_map: dict[uuid.UUID, set[uuid.UUID]] = {}
    group_names_map: dict[uuid.UUID, list[str]] = {}
    for uid, gid, gname in gm_res.all():
        group_ids_map.setdefault(uid, set()).add(gid)
        group_names_map.setdefault(uid, []).append(gname)
    # 创建人姓名批量回显(照 list_directory_users 的 IN 反查口径,勿 N+1)
    creator_ids = {u.created_by for u in users if u.created_by is not None}
    creator_names: dict[uuid.UUID, str] = {}
    if creator_ids:
        c_res = await db.execute(
            select(User.id, User.name).where(User.id.in_(creator_ids))
        )
        creator_names = {cid: cname for cid, cname in c_res.all()}
    # 系统管理员集合:1 次 OpenFGA ListUsers(方案 §4.1.3,优于 N 次 check)
    admin_ids: set[uuid.UUID] = set()
    org = await get_default_organization(db)
    if org is not None:
        _, tenant_key = org
        admin_ids = {
            uuid.UUID(aid)
            for aid in await permissions.list_users_with_relation(
                object_type="organization", object_id=tenant_key, relation="admin",
            )
        }
    claimable_ids = await resolve_claimable_creator_ids(db, get_settings())
    items: list[ClaimableUserItem] = []
    for u in users:
        decision = evaluate_claim_status(
            operator_id=user.id, access=access, target=u,
            target_group_ids=group_ids_map.get(u.id, set()),
            target_is_admin=u.id in admin_ids,
            claimable_creator_ids=claimable_ids,
        )
        # D7 回显口径(见 docstring):claimable 仅系统 admin 回显,其余 None
        created_by_name: str | None = None
        if u.created_by is not None and (
            decision.status == "already_claimed"
            or (decision.status == "claimable" and access.is_system_admin)
        ):
            created_by_name = creator_names.get(u.created_by)
        items.append(ClaimableUserItem(
            id=u.id, username=u.username, name=u.name, is_active=u.is_active,
            group_names=group_names_map.get(u.id, []),
            claim_status=decision.status, created_by_name=created_by_name,
        ))
    return ClaimableUsersOut(items=items, total=total)


@router.post("/users/{user_id}/claim", response_model=DirectoryUserOut)
async def claim_directory_user(
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008  FastAPI DI,repo 全量同款
    user: CurrentUser = Depends(get_current_user),  # noqa: B008  FastAPI DI,repo 全量同款
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008  FastAPI DI,repo 全量同款
    audit: AuditService = Depends(get_audit),  # noqa: B008  FastAPI DI,repo 全量同款
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
) -> DirectoryUserOut:
    """认领成员(F5):users.created_by → 当前用户,立即获得查看/编辑/停用/重置权限。

    并发抢占(TOCTOU,方案 §2.2 陷阱 5):事务内 SELECT ... FOR UPDATE 行锁加载
    目标,锁下调同一 evaluate_claim_status —— already_claimed 时 409 文案里的
    创建人姓名查的是锁下最新值,天然覆盖「刚被并发抢先」场景(F6)。
    ineligible → 403「你无法认领该成员」(组越权 / 系统管理员 / 本人 / 无源不可
    认领);already_claimed → 409(含最新创建人姓名);成功 commit 后写
    user_claimed 审计(audit.write 自带独立 commit,勿重复;F8)。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    # 行锁加载(防双组长并发认领互相覆盖;404 口径与其余用户端点一致)
    target = (
        await db.execute(select(User).where(User.id == user_id).with_for_update())
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(404, f"user_not_found:{user_id}")
    # 目标所属组 ids(组被删由 FK CASCADE 保证无孤儿行,与 resolve 同口径)
    g_res = await db.execute(
        select(GroupMembership.group_id).where(GroupMembership.user_id == user_id)
    )
    target_group_ids: set[uuid.UUID] = set(g_res.scalars().all())
    # 目标是否系统管理员:FGA 管理员集合 1 次 ListUsers(方案 §4.1.3)
    target_is_admin = False
    org = await get_default_organization(db)
    if org is not None:
        _, tenant_key = org
        admin_ids = await permissions.list_users_with_relation(
            object_type="organization", object_id=tenant_key, relation="admin",
        )
        target_is_admin = str(user_id) in admin_ids
    claimable_ids = await resolve_claimable_creator_ids(db, get_settings())
    decision = evaluate_claim_status(
        operator_id=user.id, access=access, target=target,
        target_group_ids=target_group_ids, target_is_admin=target_is_admin,
        claimable_creator_ids=claimable_ids,
    )
    if decision.status == "ineligible":
        raise HTTPException(403, "你无法认领该成员")
    if decision.status == "already_claimed":
        # 行锁下读到的 created_by 即最新归属:并发被抢先时 409 文案带抢先者姓名
        current_creator_name: str | None = None
        if target.created_by is not None:
            current_creator_name = (
                await db.execute(select(User.name).where(User.id == target.created_by))
            ).scalar_one_or_none()
        raise HTTPException(
            409, f"该成员已被认领(当前创建人:{current_creator_name or '—'})",
        )
    old_created_by = target.created_by
    old_created_by_name: str | None = None
    if old_created_by is not None:
        old_created_by_name = (
            await db.execute(select(User.name).where(User.id == old_created_by))
        ).scalar_one_or_none()
    target.created_by = user.id
    await db.commit()
    await audit.write(
        event_type="user_claimed",
        actor_user_id=user.id,
        details={
            "user_id": str(user_id), "username": target.username,
            "name": target.name,
            "old_created_by": str(old_created_by) if old_created_by is not None else None,
            "old_created_by_name": old_created_by_name,
            "new_created_by": str(user.id),
            "new_created_by_name": user.name,
        },
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("user claimed id=%s by claimer=%s old_created_by=%s",
             user_id, user.id, old_created_by)
    return DirectoryUserOut(
        id=target.id, username=target.username, name=target.name,
        email=target.email, is_active=target.is_active,
        must_change_password=target.must_change_password,
        created_at=target.created_at, resigned_at=target.resigned_at,
        login_locked=(await local_auth.users_login_locked([target]))[target.id],
        created_by=target.created_by,
        created_by_name=user.name,
        phone=target.phone,
    )


@router.get("/users/{user_id}", response_model=DirectoryUserDetailOut)
async def get_directory_user(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008  FastAPI DI,repo 全量同款
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
) -> DirectoryUserDetailOut:
    """用户详情(§2):基础字段 + 所属组(group_names 与 group_ids 同序,按组名排序)+ W1 登录锁定态。

    用户模块放宽(user-delegation §5.1):非 granted 403;非 admin 仅可看自己
    创建的用户(target 不存在仍 404 优先,F10)。
    """
    _ = user.id
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, f"user_not_found:{user_id}")
    if not access.is_system_admin and target.created_by != user.id:
        raise HTTPException(403, "无权查看该用户(仅可查看自己创建的用户)")
    res = await db.execute(
        select(GroupMembership, Group)
        .join(Group, Group.id == GroupMembership.group_id)
        .where(GroupMembership.user_id == user_id)
        .order_by(Group.name)
    )
    rows = res.all()
    # 创建人姓名单查(NULL → None,前端显示「—」)
    creator_name: str | None = None
    if target.created_by is not None:
        creator_name = (
            await db.execute(select(User.name).where(User.id == target.created_by))
        ).scalar_one_or_none()
    return DirectoryUserDetailOut(
        id=target.id, username=target.username, name=target.name,
        email=target.email, is_active=target.is_active,
        must_change_password=target.must_change_password,
        created_at=target.created_at, resigned_at=target.resigned_at,
        login_locked=(await local_auth.users_login_locked([target]))[target.id],
        created_by=target.created_by,
        created_by_name=creator_name,
        phone=target.phone,
        group_ids=[g.id for _gm, g in rows],
        group_names=[g.name for _gm, g in rows],
    )


@router.patch("/users/{user_id}", response_model=DirectoryUserOut)
async def update_directory_user(
    user_id: uuid.UUID,
    payload: UserUpdateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
    ctx: dict = Depends(get_request_context),  # type: ignore[type-arg]  # noqa: B008  FastAPI DI,repo 全量同款
) -> DirectoryUserOut:
    """编辑用户(§3/D3):name / email 原值更新 + group_ids 全量同步 diff。

    先校验(用户存在 / 组 id 全存在,任一无效 422 且不变更)→ name/email 落库
    → 组 diff:added 走加成员双写、removed 走移成员双写(各记成员审计);
    总审计 user_updated(details.changes 含 old/new)。
    用户模块放宽(user-delegation §13):非 granted 403;非 admin 仅可编辑自己
    创建的用户(404 优先,归属不符 403),且 group_ids ⊆ 授权目标组(越权组
    422,与建号端点同款 invalid_group_ids marker+括注);全量同步语义不变 ——
    自建用户当前持有的越界组(如 admin 后加的)随本次同步移除,以提交终态为准;
    审计事件仍 user_updated(actor 已天然区分身份)。
    member-claim(2026-12-07 §4.1.5):created_by 仅系统管理员可改(未传=不动,
    非 admin 传了 403 / null·本人·不存在·已停用 422),变更记入
    changes.created_by(old/new 含姓名,F9)。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, f"user_not_found:{user_id}")
    if not access.is_system_admin and target.created_by != user.id:
        raise HTTPException(403, "无权编辑该用户(仅可编辑自己创建的用户)")

    # F4.3 原子性:组 id 全量预校验,任一无效 → 422,不做任何变更
    want_ids: list[uuid.UUID] | None = None
    groups: dict[uuid.UUID, Group] = {}
    if payload.group_ids is not None:
        want_ids, groups = await _load_groups_for_ids(db, payload.group_ids)
        # §13:非 admin 编辑的 group_ids ⊆ 授权目标组(越权组 422,与建号端点
        # 同款 invalid_group_ids marker+括注;404/归属 403 先于此)
        if not access.is_system_admin:
            unallowed = [gid for gid in want_ids if gid not in access.allowed_group_ids]
            if unallowed:
                raise HTTPException(
                    422,
                    f"invalid_group_ids:{','.join(str(g) for g in unallowed)}"
                    "(无权限使用的用户组)",
                )

    # name / email:email 显式 null=清空(D6),以 model_fields_set 区分「未传」
    changes: dict[str, object] = {}
    # created_by 仅系统管理员可改(member-claim 方案 §4.1.5):「未传=不动」完全
    # 向后兼容(model_fields_set 判定,与 email 同款);非 admin 传了 → 403(值
    # 相同也拒,杜绝非管理员绕过前端探测/篡改);显式 null → 422(D5 不允许清空);
    # 新创建人=目标本人 / 不存在 / 已停用 → 422。全部校验在 commit 前,与组 id
    # 校验同事务保证整次 PATCH 原子性;实际变更才记 changes["created_by"]
    # (D6 与 name/email/groups 同构,未改不产生 diff)
    if "created_by" in payload.model_fields_set:
        if not access.is_system_admin:
            raise HTTPException(403, "仅系统管理员可修改账号创建人")
        if payload.created_by is None:
            raise HTTPException(422, "创建人不能为空")
        if payload.created_by == target.id:
            raise HTTPException(422, "不能将账号创建人设为该用户本人")
        if payload.created_by != target.created_by:
            new_creator = await db.get(User, payload.created_by)
            if new_creator is None:
                raise HTTPException(
                    422, f"invalid_created_by:创建人不存在({payload.created_by})",
                )
            if not new_creator.is_active:
                raise HTTPException(422, "不能将已停用用户设为创建人")
            old_creator_name: str | None = None
            if target.created_by is not None:
                old_creator_name = (
                    await db.execute(
                        select(User.name).where(User.id == target.created_by)
                    )
                ).scalar_one_or_none()
            changes["created_by"] = {
                "old": str(target.created_by) if target.created_by is not None else None,
                "new": str(payload.created_by),
                "old_name": old_creator_name,
                "new_name": new_creator.name,
            }
            target.created_by = payload.created_by
    if payload.name is not None and payload.name != target.name:
        changes["name"] = {"old": target.name, "new": payload.name}
        target.name = payload.name
    if "email" in payload.model_fields_set and payload.email != target.email:
        changes["email"] = {"old": target.email, "new": payload.email}
        target.email = payload.email
    await db.commit()

    # D3 全量同步:以 group_memberships 现状为基线 diff(added 按入参序)
    groups_added: list[dict[str, str]] = []
    groups_removed: list[dict[str, str]] = []
    if want_ids is not None:
        res = await db.execute(
            select(GroupMembership, Group)
            .join(Group, Group.id == GroupMembership.group_id)
            .where(GroupMembership.user_id == user_id)
        )
        current: dict[uuid.UUID, Group] = {gm.group_id: g for gm, g in res.all()}
        want_set = set(want_ids)
        for gid in want_ids:
            if gid in current:
                continue
            await add_user_to_group_audited(
                db=db, permissions=permissions, audit=audit,
                actor_user_id=user.id, group=groups[gid], user=target, ctx=ctx,
            )
            groups_added.append({"group_id": str(gid), "group_name": groups[gid].name})
        for gid, g in current.items():
            if gid in want_set:
                continue
            await _remove_membership(
                db=db, permissions=permissions, audit=audit, request=request,
                actor_user_id=user.id, group=g, user=target,
            )
            groups_removed.append({"group_id": str(gid), "group_name": g.name})

    changes["groups_added"] = groups_added
    changes["groups_removed"] = groups_removed
    await audit.write(
        event_type="user_updated",
        actor_user_id=user.id,
        details={"user_id": str(user_id), "username": target.username, "changes": changes},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("user updated id=%s by admin=%s added=%d removed=%d",
             user_id, user.id, len(groups_added), len(groups_removed))
    # created_by_name 回显:commit 后按最新 created_by 单查姓名(NULL → None;
    # created_by 随本次编辑变更时回显的自然是新创建人)
    creator_name: str | None = None
    if target.created_by is not None:
        creator_name = (
            await db.execute(select(User.name).where(User.id == target.created_by))
        ).scalar_one_or_none()
    return DirectoryUserOut(
        id=target.id, username=target.username, name=target.name,
        email=target.email, is_active=target.is_active,
        must_change_password=target.must_change_password,
        created_at=target.created_at, resigned_at=target.resigned_at,
        login_locked=(await local_auth.users_login_locked([target]))[target.id],
        created_by=target.created_by,
        created_by_name=creator_name,
        phone=target.phone,
    )


async def _get_active_user(db: AsyncSession, user_id: uuid.UUID, what: str) -> User:
    u = await db.get(User, user_id)
    if u is None:
        raise HTTPException(404, f"user not found:{user_id}")
    if not u.is_active and what != "enable":
        raise HTTPException(409, "用户已禁用,先启用再操作")
    return u


@router.post("/users/{user_id}/disable")
async def disable_directory_user(
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> dict[str, object]:
    """禁用(离职=手动禁用):revoke_user_completely 撤全部 tuple + is_active=false + audit。

    用户模块放宽(user-delegation §13):非 granted 403;非 admin 仅可停用自己
    创建的用户(404 优先,归属不符 403);revoke 全部 tuple + 吊销 PAT + 审计
    逻辑零改动。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, f"user not found:{user_id}")
    if not access.is_system_admin and target.created_by != user.id:
        raise HTTPException(403, "无权停用该用户(仅可停用自己创建的用户)")
    if not target.is_active:
        raise HTTPException(409, "用户已处于禁用状态")

    n = await permissions.revoke_user_completely(str(user_id))
    target.is_active = False
    target.resigned_at = datetime.now(UTC)
    # D13 第五处挂钩:禁用 ⇒ 吊销该用户全部活跃 PAT。必须在同一事务 commit 之前
    # (否则重新启用后旧 PAT 会复活 —— 禁用只拦截认证、不吊销令牌);
    # 审计在 commit 之后逐条写(actor=admin, reason=user_disabled)。
    revoked_tokens = await revoke_user_tokens(db, user_id=user_id, reason="user_disabled")
    await db.commit()

    await audit.write(
        event_type="user_disabled",
        actor_user_id=user.id,
        details={"user_id": str(user_id), "username": target.username,
                 "name": target.name, "tuples_revoked": n},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    for ref in revoked_tokens:
        await audit.write(
            event_type="token_revoked",
            actor_user_id=user.id,
            details={
                "user_id": str(user_id),
                "token_id": str(ref.id),
                "token_prefix": ref.token_prefix,
                "reason": "user_disabled",
                "actor": "admin",
            },
            request_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    log.info("user disabled id=%s by admin=%s tuples_revoked=%d tokens_revoked=%d",
             user_id, user.id, n, len(revoked_tokens))
    return {"ok": True, "user_id": str(user_id), "tuples_revoked": n}


@router.post("/users/{user_id}/enable")
async def enable_directory_user(
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> dict[str, object]:
    """启用:is_active=true + 恢复组织成员 tuple + 按 group_memberships 重建组 tuple(F6)。

    禁用时 revoke_user_completely 撤掉了全部 tuple(含 group#member),但
    group_memberships 表行保留 —— 启用必须逐条重建,否则 UI 显示还在组里、
    OpenFGA 里没有 tuple,组带来的项目权限静默失效。
    用户模块放宽(user-delegation §13/D10):与 disable 对称开放,否则非管理员
    停用后无人可恢复;非 granted 403;非 admin 仅可启用自己创建的用户
    (404 优先,归属不符 403 且先于状态 409);恢复逻辑零改动。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, f"user not found:{user_id}")
    if not access.is_system_admin and target.created_by != user.id:
        raise HTTPException(403, "无权启用该用户(仅可启用自己创建的用户)")
    if target.is_active:
        raise HTTPException(409, "用户已是启用状态")

    target.is_active = True
    target.resigned_at = None
    await db.commit()

    org = await get_default_organization(db)
    if org:
        _, tenant_key = org
        try:
            await permissions.add_user_to_organization(
                organization_tenant_key=tenant_key, user_id=str(user_id),
            )
        except Exception as e:
            log.warning("enable user org member tuple fail user=%s err=%s", user_id, e)

    # 重建组内成员 tuple(F6:disable 时被撤,DB 行保留)
    gm_res = await db.execute(
        select(GroupMembership).where(GroupMembership.user_id == user_id)
    )
    groups_restored = 0
    for gm in gm_res.scalars().all():
        try:
            await permissions.add_user_to_group(
                group_id=str(gm.group_id), user_id=str(user_id),
            )
            groups_restored += 1
        except Exception as e:
            log.warning(
                "enable user group tuple fail user=%s group=%s err=%s",
                user_id, gm.group_id, e,
            )

    await audit.write(
        event_type="user_enabled",
        actor_user_id=user.id,
        details={
            "user_id": str(user_id), "username": target.username, "name": target.name,
            "groups_restored": groups_restored,
        },
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("user enabled id=%s by admin=%s groups_restored=%d",
             user_id, user.id, groups_restored)
    return {"ok": True, "user_id": str(user_id), "groups_restored": groups_restored}


@router.post("/users/{user_id}/reset-password", response_model=UserResetPasswordOut)
async def reset_directory_user_password(
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    permissions: PermissionsService = Depends(get_permissions),  # noqa: B008  FastAPI DI,repo 全量同款
    audit: AuditService = Depends(get_audit),
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
) -> UserResetPasswordOut:
    """admin 重置密码:新临时密码 + must_change_password=true(不留改密能力给普通流程)。

    W1(决策 2):重置密码语义上伴随解锁 —— 顺带清三形态 user 维度登录锁与
    失败计数(与 unlock 端点共用 clear_locks;IP 维度不在此连带清)。
    用户模块放宽(user-delegation §5.1):非 granted 403;非 admin 仅可重置
    自己创建的用户(target 不存在仍 404 优先,F9)。
    """
    access = await resolve_user_module_access(db, permissions, user.id)
    if not access.granted:
        raise HTTPException(403, "无用户模块权限")
    target = await _get_active_user(db, user_id, "reset")
    if not access.is_system_admin and target.created_by != user.id:
        raise HTTPException(403, "无权重置该用户密码(仅可重置自己创建的用户)")
    temp_pw = generate_temp_password()
    target.password_hash = hash_password(temp_pw)
    target.must_change_password = True
    # D13 第二处挂钩:管理员重置密码 ⇒ 吊销该用户全部活跃 PAT(同事务 commit 之前);
    # 审计在 commit 之后逐条写(actor=admin, reason=password_changed)
    revoked_tokens = await revoke_user_tokens(db, user_id=user_id, reason="password_changed")
    await db.commit()

    cleared = await local_auth.clear_locks(target)
    await audit.write(
        event_type="user_password_reset",
        actor_user_id=user.id,
        details={"user_id": str(user_id), "username": target.username, "name": target.name,
                 "login_locks_cleared_forms": cleared.forms},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    for ref in revoked_tokens:
        await audit.write(
            event_type="token_revoked",
            actor_user_id=user.id,
            details={
                "user_id": str(user_id),
                "token_id": str(ref.id),
                "token_prefix": ref.token_prefix,
                "reason": "password_changed",
                "actor": "admin",
            },
            request_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    log.info("password reset user=%s by admin=%s locks_cleared=%s tokens_revoked=%d",
             user_id, user.id, cleared.forms, len(revoked_tokens))
    return UserResetPasswordOut(temporary_password=temp_pw)


@router.post("/users/{user_id}/unlock")
async def unlock_directory_user(
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008  FastAPI DI,repo 全量同款
    user: CurrentUser = Depends(require_system_admin),  # noqa: B008  FastAPI DI,repo 全量同款
    audit: AuditService = Depends(get_audit),  # noqa: B008  FastAPI DI,repo 全量同款
    local_auth: LocalAuthService = Depends(get_local_auth),  # noqa: B008  FastAPI DI,repo 全量同款
) -> dict[str, object]:
    """管理员重置登录锁定(W1,方案 §1.2;与 reset-password 同构的行操作)。

    - user 维度:对 {username,email,name} 三形态逐一 DEL auth:lock:user:{u} +
      auth:fail:user:{u},u 取非空去重 lower()(登录三级匹配会把失败散落三种
      key,漏形态 = 静默清空);
    - **IP 维度连带清**(方案决策 1):is_locked 任一维度命中即 429,只解 user
      维度时同 IP 锁仍拦(W2a 落地前公网入口更是全员共用一个 IP 桶,不连带清
      解锁大概率无效)—— 反查近 24h local_login_failed(details.username 存的
      是原始输入未 lower,比对须按 lower 口径,精确匹配会静默漏清)的
      request_ip 去重集,一并 DEL auth:lock:ip / auth:fail:ip。连带清会短暂
      削弱对该 IP 的暴力破解防护(15 分钟窗口),系统 admin 门槛下可接受;
    - 审计 user_login_unlocked(details 记实际清除的形态与 IP 集;name 形态
      key 跨显示名相同的用户共享,清单供事后解释)。
    """
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, f"user not found:{user_id}")

    cleared = await local_auth.clear_locks(target)

    # IP 连带清:近 24h 该用户名三形态的登录失败来源 IP 去重集
    # (request_ip 是审计列;details.username 是 JSONB,.astext 后 lower 比对)
    forms = LocalAuthService.user_key_forms(target)
    since = datetime.now(UTC) - timedelta(hours=24)
    res = await db.execute(
        select(AuditEvent.request_ip)
        .where(
            AuditEvent.event_type == "local_login_failed",
            AuditEvent.event_time >= since,
            func.lower(AuditEvent.details["username"].astext).in_(forms),
            AuditEvent.request_ip.isnot(None),
        )
        .distinct()
    )
    failed_ips = [row[0] for row in res.all() if row[0] is not None]
    cleared_ips = await local_auth.clear_ip_locks(failed_ips)

    await audit.write(
        event_type="user_login_unlocked",
        actor_user_id=user.id,
        details={
            "user_id": str(user_id), "username": target.username,
            "name": target.name,
            "cleared_user_forms": cleared.forms,
            "cleared_ips": cleared_ips,
            "was_locked": cleared.was_locked,
        },
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("user unlocked id=%s by admin=%s forms=%s ips=%d",
             user_id, user.id, cleared.forms, len(cleared_ips))
    return {
        "cleared_user_forms": cleared.forms,
        "cleared_ips": cleared_ips,
        "was_locked": cleared.was_locked,
    }


# ─── groups ───────────────────────────────────────────────────────────────────
class DirectoryGroupOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    member_count: int
    created_at: datetime
    # 组级「新建项目」权限(方案 §2.2):读接口按 FGA tuple 真实态回显;
    # create/update 响应按入参 flag 回填(真实态以列表刷新为准)
    can_create_project: bool = False
    # F6.2:组级「删除项目」开关,语义与 can_create_project 完全一致
    can_delete_project: bool = False
    # 目录模板方案 §4.3:组级「管理目录模板」开关(第 3 个 flag),语义同上
    can_manage_folder_templates: bool = False
    # 艺人账号内嵌方案 §4.3:组级「新建项目时创建艺人账号」开关(第 4 个 flag),
    # 语义同上;与 can_create_project 后端正交(方案 D2)
    can_create_artist_account: bool = False
    # 2026-10-16 组级「删除文件/文件夹」开关(第 5 个 flag),语义与
    # can_delete_project 完全一致;置位组织开关只对非 sensitive 资产/夹生效
    # (守门在 assets/folders 路由,见需求文档 F3-F8)
    can_delete_files: bool = False
    # 2026-11-06 统计面板方案 §3.3:组级「统计面板」父开关(第 6 个 flag),
    # 语义与 can_create_project 完全一致;仅控面板入口,两个子 flag 守门另合取本 flag
    can_view_stats: bool = False
    # 组级「使用统计」子开关(第 7 个 flag);守门口径 = org admin ∨ (父 ∧ 本 flag)
    can_view_usage_stats: bool = False
    # 组级「文件上传数量统计」子开关(第 8 个 flag);守门口径同上合取
    can_view_upload_stats: bool = False
    # 2026-12-24 项目重复文件清理方案 §5.4:组级「检测与清理重复文件」开关
    # (第 9 个 flag),语义与 can_delete_files 完全一致;置位组织开关只对非
    # sensitive 目录生效(守门在 projects /duplicates 路由)
    can_clean_duplicates: bool = False
    # 用户模块组级授权(user-delegation,2026-11-15):本组被授权的目标组集合,
    # 读接口按 user_create_grants 真实态回显;ids 与 names 同序,按目标组名排序。
    # 空集合 = 未开放用户模块(授权态 = 集合非空,方案 D1 无独立 bool 开关)
    user_create_group_ids: list[uuid.UUID] = []
    user_create_group_names: list[str] = []


class GroupCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    # 置位 = 写 organization#project_creator 的 group:<gid>#member tuple
    can_create_project: bool = False
    # F6.2:置位 = 写 organization#project_deleter 的 group:<gid>#member tuple
    can_delete_project: bool = False
    # 目录模板方案 §4.3:置位 = 写 organization#folder_template_manager tuple
    can_manage_folder_templates: bool = False
    # 艺人账号内嵌方案 §4.3:置位 = 写 organization#artist_account_creator tuple
    can_create_artist_account: bool = False
    # 2026-10-16:置位 = 写 organization#file_deleter tuple(删除文件/文件夹)
    can_delete_files: bool = False
    # 2026-11-06 统计面板方案 §3.3:置位 = 写 organization#stats_viewer tuple(统计面板父开关)
    can_view_stats: bool = False
    # 2026-11-06:置位 = 写 organization#usage_stats_viewer tuple(使用统计子开关)
    can_view_usage_stats: bool = False
    # 2026-11-06:置位 = 写 organization#upload_stats_viewer tuple(文件上传数量统计子开关)
    can_view_upload_stats: bool = False
    # 2026-12-24 项目重复文件清理方案 §5.4:置位 = 写 organization#duplicate_cleaner
    # tuple(检测与清理重复文件)
    can_clean_duplicates: bool = False
    # 用户模块组级授权(user-delegation §5.2):新建用户时可选择的目标组集合,
    # 落 user_create_grants 行(非 FGA,方案 D2);空 = 不开放用户模块。
    # 目标组存在性 / ≤50 校验在路由层(_load_groups_for_ids,422 带 invalid_group_ids)
    user_create_group_ids: list[uuid.UUID] = []


class GroupUpdateIn(BaseModel):
    # tri-state(方案 §2.2):None(缺省)= 不动 —— PATCH 惯例是省略即不动,
    # 非 Optional 布尔会让仅改名的不带字段 PATCH 解析成 False **静默撤权**;
    # true = 写 tuple / false = 删 tuple
    name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    can_create_project: bool | None = None
    # F6.2:tri-state 同 can_create_project(None=不动 / true=写 / false=删)
    can_delete_project: bool | None = None
    # 目录模板方案 §4.3:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_manage_folder_templates: bool | None = None
    # 艺人账号内嵌方案 §4.3:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_create_artist_account: bool | None = None
    # 2026-10-16:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_delete_files: bool | None = None
    # 2026-11-06 统计面板方案 §3.3:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_view_stats: bool | None = None
    # 2026-11-06:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_view_usage_stats: bool | None = None
    # 2026-11-06:tri-state 同 can_delete_project(None=不动 / true=写 / false=删)
    can_view_upload_stats: bool | None = None
    # 2026-12-24 项目重复文件清理方案 §5.4:tri-state 同 can_delete_project
    # (None=不动 / true=写 / false=删)
    can_clean_duplicates: bool | None = None
    # 用户模块组级授权(user-delegation §5.2)tri-state(None=不动 / list=全量
    # 替换终态 / []=撤销授权);无 tri-state bool —— 授权态即集合非空(方案 D1)
    user_create_group_ids: list[uuid.UUID] | None = None


class GroupMemberOut(BaseModel):
    user_id: uuid.UUID
    username: str | None
    name: str
    email: str | None
    is_active: bool


class GroupMemberAddIn(BaseModel):
    user_id: uuid.UUID


# ─── 组级「新建/删除项目」flag ↔ FGA tuple(方案 §2.2 / F6.2)──────────────────
async def _read_flag_group_ids(
    permissions: PermissionsService,
    db: AsyncSession,
    relation: str,
) -> set[uuid.UUID]:
    """定向 read default org 上指定 relation(project_creator / project_deleter /
    file_deleter / folder_template_manager / artist_account_creator / stats_viewer /
    usage_stats_viewer / upload_stats_viewer / duplicate_cleaner)置位组 id 集合。

    **必须带 relation 过滤**:不带 relation 的全量 read 撞 OpenFGA read 单页上限
    (organization 上每个启用用户一条 #member tuple,百人级单页必漏);
    置位组量小单页即回。FGA 异常尽力而为 → 空集 + log,组列表照常返回
    (管理员见「开着却显示关」重试 PATCH 即补写)。
    """
    org = await get_default_organization(db)
    if org is None:
        log.warning("read %s tuples skipped:no default org", relation)
        return set()
    _, tenant_key = org
    try:
        tuples = await permissions.read_all_tuples(
            object_type="organization", object_id=tenant_key, relation=relation,
        )
    except Exception as e:  # noqa: BLE001
        log.warning("read %s tuples fail err=%s", relation, e)
        return set()
    out: set[uuid.UUID] = set()
    for t_user, _t_rel, _t_obj in tuples:
        # UI 只写组主体;user 直授留口(方案 §6)本期无写入路径,防御性跳过
        if not t_user.startswith("group:"):
            continue
        gid = t_user.split(":", 1)[1].rsplit("#", 1)[0]
        try:
            out.add(uuid.UUID(gid))
        except ValueError:
            continue
    return out


async def _sync_group_org_flag(
    permissions: PermissionsService,
    db: AsyncSession,
    group_id: uuid.UUID,
    *,
    relation: str,
    enable: bool,
) -> None:
    """组 flag → organization:<tenant> 上 group:<gid>#member tuple 写/删(泛化版)。

    relation=project_creator(§2.2)/ project_deleter(F6.2)/ file_deleter(2026-10-16
    组删除授权)/ folder_template_manager(目录模板方案 §4.3)/ artist_account_creator
    (艺人账号内嵌方案 §4.3)/ stats_viewer / usage_stats_viewer / upload_stats_viewer
    (2026-11-06 统计面板方案 §3.3)/ duplicate_cleaner(2026-12-24 项目重复文件清理
    方案 §5.4;relation 由 store.fga.yaml model 声明,本路由只按既有
    tuple 格式写入/删除)。尽力而为,
    不 500(先例 create_directory_user 的 org member tuple):flag 读回展示的是真实
    tuple 状态,写失败仅 log.warning,管理员重试 PATCH 即补写。tuple 读写一律走
    PermissionsService 小方法,路由不摸 _client。
    """
    org = await get_default_organization(db)
    if org is None:
        log.warning("group %s sync skipped:no default org group=%s", relation, group_id)
        return
    _, tenant_key = org
    subject = fmt_subject("group", str(group_id))
    try:
        if enable:
            await permissions.add_org_relation(
                organization_tenant_key=tenant_key,
                subject=subject,
                relation=relation,
            )
        else:
            # remove_org_relation 内部吞 is_not_exists_error:重复清除幂等
            await permissions.remove_org_relation(
                organization_tenant_key=tenant_key,
                subject=subject,
                relation=relation,
            )
    except Exception as e:  # noqa: BLE001
        if enable and is_already_exists_error(e):
            return  # 重复置位(如 true→true 的 PATCH),幂等成功
        log.warning(
            "group %s tuple sync fail group=%s enable=%s err=%s",
            relation, group_id, enable, e,
        )


# ─── 用户模块组级授权 ↔ user_create_grants 表(user-delegation,2026-11-15)────
async def _read_user_create_grants(
    db: AsyncSession,
    *,
    group_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, list[tuple[uuid.UUID, str]]]:
    """读 user_create_grants 真实态:{授权组 id: [(目标组 id, 目标组名), ...]}。

    join groups 取目标组名,ORDER BY 目标组名(出参 user_create_group_ids 与
    user_create_group_names 同序契约);目标组被删由 FK CASCADE 保证无孤儿行。
    group_id 传则只读该组(PATCH 响应),不传全量(组列表)。
    """
    stmt = (
        select(UserCreateGrant.group_id, UserCreateGrant.target_group_id, Group.name)
        .join(Group, Group.id == UserCreateGrant.target_group_id)
        .order_by(Group.name)
    )
    if group_id is not None:
        stmt = stmt.where(UserCreateGrant.group_id == group_id)
    res = await db.execute(stmt)
    out: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
    for gid, tid, tname in res.all():
        out.setdefault(gid, []).append((tid, tname))
    return out


async def _apply_user_create_grants(
    db: AsyncSession,
    *,
    group: Group,
    want_ids: list[uuid.UUID],
    targets: dict[uuid.UUID, Group],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """把 group 的 user_create_grants 全量同步为 want_ids(diff 加删;终态=入参)。

    调用方先经 _load_groups_for_ids 校验(422 invalid_group_ids),本函数只做
    纯 DB 行加删、**不 commit**(组 create/PATCH 与组行同事务提交);返回
    (added, removed),元素 {"group_id","group_name"} 仿 user_updated 的
    groups_added 结构(group_updated 审计 diff 用,F12)。
    """
    res = await db.execute(
        select(UserCreateGrant.target_group_id)
        .where(UserCreateGrant.group_id == group.id)
    )
    current = set(res.scalars().all())
    want_set = set(want_ids)
    added = [
        {"group_id": str(tid), "group_name": targets[tid].name}
        for tid in want_ids if tid not in current
    ]
    for tid in want_ids:
        if tid not in current:
            db.add(UserCreateGrant(group_id=group.id, target_group_id=tid))
    removed: list[dict[str, str]] = []
    to_remove = current - want_set
    if to_remove:
        names_res = await db.execute(
            select(Group.id, Group.name).where(Group.id.in_(to_remove))
        )
        name_map: dict[uuid.UUID, str] = {g_id: g_name for g_id, g_name in names_res.all()}
        removed = [
            {"group_id": str(tid), "group_name": name_map.get(tid, str(tid))}
            for tid in sorted(to_remove, key=lambda t: name_map.get(t, str(t)))
        ]
        await db.execute(
            delete(UserCreateGrant).where(
                UserCreateGrant.group_id == group.id,
                UserCreateGrant.target_group_id.in_(to_remove),
            )
        )
    return added, removed


@router.get("/groups", response_model=list[DirectoryGroupOut])
async def list_directory_groups(
    q: str = Query("", description="name / description 模糊"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
) -> list[DirectoryGroupOut]:
    """组列表(带成员数)+ creator/deleter/delete-files/folder-template/artist-account
    + 统计父/子三 flag 读回(定向 read,§2.2/F6.2/§4.3/艺人账号内嵌方案 §4.3/
    2026-10-16 组删除授权/2026-11-06 统计面板方案 §3.3)+ 用户模块授权目标组
    (user_create_grants 一次全量读,ids/names 同序按目标组名排序,F4)。

    编辑弹窗数据来自列表行(无组详情路由),flag 按 FGA tuple 真实态回显;
    read 异常时尽力而为回 False,不阻塞列表。
    """
    _ = user.id
    term = q.strip()
    where = None
    if term:
        like = f"%{term}%"
        where = (func.lower(Group.name).like(func.lower(like))
                 | func.lower(func.coalesce(Group.description, "")).like(func.lower(like)))
    count = func.count(GroupMembership.user_id)
    stmt = (
        select(Group, count)
        .outerjoin(GroupMembership, GroupMembership.group_id == Group.id)
        .group_by(Group.id)
        .order_by(Group.created_at.desc())
        .limit(limit).offset(offset)
    )
    if where is not None:
        stmt = stmt.where(where)
    res = await db.execute(stmt)
    rows = list(res.all())
    creator_ids = await _read_flag_group_ids(permissions, db, "project_creator")
    deleter_ids = await _read_flag_group_ids(permissions, db, "project_deleter")
    file_deleter_ids = await _read_flag_group_ids(permissions, db, "file_deleter")
    folder_tmpl_ids = await _read_flag_group_ids(permissions, db, "folder_template_manager")
    artist_ids = await _read_flag_group_ids(permissions, db, "artist_account_creator")
    # 统计面板三 flag(2026-11-06 统计面板方案 §3.3):组列表串行 FGA read 5→8 次
    # (文档已记,组量小可接受;gather 并行化是可选项,勿当性能问题误修)
    stats_ids = await _read_flag_group_ids(permissions, db, "stats_viewer")
    usage_stats_ids = await _read_flag_group_ids(permissions, db, "usage_stats_viewer")
    upload_stats_ids = await _read_flag_group_ids(permissions, db, "upload_stats_viewer")
    # 2026-12-24 项目重复文件清理方案 §5.4:第 9 个 flag 同款读回(串行 FGA read 8→9 次)
    dup_cleaner_ids = await _read_flag_group_ids(permissions, db, "duplicate_cleaner")
    grants_map = await _read_user_create_grants(db)
    return [
        DirectoryGroupOut(
            id=g.id, name=g.name, description=g.description,
            member_count=cnt, created_at=g.created_at,
            can_create_project=g.id in creator_ids,
            can_delete_project=g.id in deleter_ids,
            can_delete_files=g.id in file_deleter_ids,
            can_manage_folder_templates=g.id in folder_tmpl_ids,
            can_create_artist_account=g.id in artist_ids,
            can_view_stats=g.id in stats_ids,
            can_view_usage_stats=g.id in usage_stats_ids,
            can_view_upload_stats=g.id in upload_stats_ids,
            can_clean_duplicates=g.id in dup_cleaner_ids,
            user_create_group_ids=[t for t, _n in grants_map.get(g.id, [])],
            user_create_group_names=[n for _t, n in grants_map.get(g.id, [])],
        )
        for g, cnt in rows
    ]


@router.post("/groups", response_model=DirectoryGroupOut, status_code=201)
async def create_directory_group(
    payload: GroupCreateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> DirectoryGroupOut:
    """创建本地组(name unique);置位 flag 时写对应 org tuple(尽力而为,§2.2/F6.2/§4.3/艺人账号内嵌方案 §4.3/2026-10-16 组删除授权/2026-11-06 统计面板方案 §3.3);user_create_group_ids 同步 user_create_grants 行(同事务,user-delegation §5.2)。"""
    dup = await db.execute(select(Group).where(Group.name == payload.name))
    if dup.scalar_one_or_none() is not None:
        raise HTTPException(409, f"组名已存在:{payload.name}")
    # 用户模块授权:目标组存在性 / ≤50 校验在任何落库前(422 原子性惯例,
    # 复用 _load_groups_for_ids);组行与授权行同事务提交
    grant_target_ids, grant_targets = await _load_groups_for_ids(
        db, payload.user_create_group_ids,
    )
    g = Group(name=payload.name, description=payload.description or None)
    db.add(g)
    # flush 拿 g.id(uuid7 default 在 flush 才赋值),授权行与组行同事务落库
    await db.flush()
    for tid in grant_target_ids:
        db.add(UserCreateGrant(group_id=g.id, target_group_id=tid))
    await db.commit()
    await db.refresh(g)
    # tuple 写在 DB 提交后,尽力而为不 500(方案 §2.2;响应按入参 flag 回填,
    # 真实态以列表刷新为准)
    if payload.can_create_project:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="project_creator", enable=True,
        )
    if payload.can_delete_project:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="project_deleter", enable=True,
        )
    if payload.can_delete_files:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="file_deleter", enable=True,
        )
    if payload.can_manage_folder_templates:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="folder_template_manager", enable=True,
        )
    if payload.can_create_artist_account:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="artist_account_creator", enable=True,
        )
    # 2026-11-06 统计面板方案 §3.3:三 flag 同款置位
    if payload.can_view_stats:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="stats_viewer", enable=True,
        )
    if payload.can_view_usage_stats:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="usage_stats_viewer", enable=True,
        )
    if payload.can_view_upload_stats:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="upload_stats_viewer", enable=True,
        )
    # 2026-12-24 项目重复文件清理方案 §5.4:同款置位
    if payload.can_clean_duplicates:
        await _sync_group_org_flag(
            permissions, db, g.id, relation="duplicate_cleaner", enable=True,
        )
    # 出参/审计的目标组序:按目标组名排序(与列表读回口径一致)
    ordered_grant_ids = sorted(grant_target_ids, key=lambda t: grant_targets[t].name)
    await audit.write(
        event_type="group_created",
        actor_user_id=user.id,
        details={"group_id": str(g.id), "name": g.name,
                 "can_create_project": payload.can_create_project,
                 "can_delete_project": payload.can_delete_project,
                 "can_delete_files": payload.can_delete_files,
                 "can_manage_folder_templates": payload.can_manage_folder_templates,
                 "can_create_artist_account": payload.can_create_artist_account,
                 "can_view_stats": payload.can_view_stats,
                 "can_view_usage_stats": payload.can_view_usage_stats,
                 "can_view_upload_stats": payload.can_view_upload_stats,
                 "can_clean_duplicates": payload.can_clean_duplicates,
                 "user_create_group_ids": [str(t) for t in ordered_grant_ids]},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("group created id=%s name=%s by admin=%s creator=%s deleter=%s "
             "file_deleter=%s folder_tmpl=%s artist=%s stats=%s usage_stats=%s "
             "upload_stats=%s user_create_grants=%d",
             g.id, g.name, user.id, payload.can_create_project,
             payload.can_delete_project, payload.can_delete_files,
             payload.can_manage_folder_templates,
             payload.can_create_artist_account,
             payload.can_view_stats, payload.can_view_usage_stats,
             payload.can_view_upload_stats, len(ordered_grant_ids))
    return DirectoryGroupOut(
        id=g.id, name=g.name, description=g.description,
        member_count=0, created_at=g.created_at,
        can_create_project=payload.can_create_project,
        can_delete_project=payload.can_delete_project,
        can_delete_files=payload.can_delete_files,
        can_manage_folder_templates=payload.can_manage_folder_templates,
        can_create_artist_account=payload.can_create_artist_account,
        can_view_stats=payload.can_view_stats,
        can_view_usage_stats=payload.can_view_usage_stats,
        can_view_upload_stats=payload.can_view_upload_stats,
        can_clean_duplicates=payload.can_clean_duplicates,
        user_create_group_ids=ordered_grant_ids,
        user_create_group_names=[grant_targets[t].name for t in ordered_grant_ids],
    )


@router.patch("/groups/{group_id}", response_model=DirectoryGroupOut)
async def update_directory_group(
    group_id: uuid.UUID,
    payload: GroupUpdateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> DirectoryGroupOut:
    """改组名 / 描述;can_create_project / can_delete_project / can_delete_files / can_manage_folder_templates / can_create_artist_account / can_view_stats / can_view_usage_stats / can_view_upload_stats tri-state(None=不动 / true=写 / false=删);user_create_group_ids tri-state(None=不动 / list=全量替换终态 / []=撤销,user-delegation §5.2)。"""
    g = await db.get(Group, group_id)
    if g is None:
        raise HTTPException(404, f"group not found:{group_id}")
    if payload.name is not None and payload.name != g.name:
        dup = await db.execute(select(Group).where(Group.name == payload.name))
        if dup.scalar_one_or_none() is not None:
            raise HTTPException(409, f"组名已存在:{payload.name}")
        g.name = payload.name
    if payload.description is not None:
        g.description = payload.description or None
    # 用户模块授权 tri-state:校验在任何落库前(422 原子性惯例,复用
    # _load_groups_for_ids);diff 行加删与 name/desc 同事务提交
    grants_added: list[dict[str, str]] = []
    grants_removed: list[dict[str, str]] = []
    if payload.user_create_group_ids is not None:
        grant_want_ids, grant_targets = await _load_groups_for_ids(
            db, payload.user_create_group_ids,
        )
        grants_added, grants_removed = await _apply_user_create_grants(
            db, group=g, want_ids=grant_want_ids, targets=grant_targets,
        )
    await db.commit()
    await db.refresh(g)
    # tri-state:仅改名的不带字段 PATCH(None)→ tuple 不动,防静默撤权(§2.2)
    if payload.can_create_project is not None:
        await _sync_group_org_flag(
            permissions, db, group_id, relation="project_creator",
            enable=payload.can_create_project,
        )
    # F6.2:deleter 同款 tri-state;审计要 {old,new},先读写前真实态
    deleter_old: bool | None = None
    if payload.can_delete_project is not None:
        deleter_old = group_id in await _read_flag_group_ids(permissions, db, "project_deleter")
        await _sync_group_org_flag(
            permissions, db, group_id, relation="project_deleter",
            enable=payload.can_delete_project,
        )
    # 2026-10-16 组删除授权:file_deleter 同款 tri-state + 审计 {old,new}
    file_deleter_old: bool | None = None
    if payload.can_delete_files is not None:
        file_deleter_old = group_id in await _read_flag_group_ids(
            permissions, db, "file_deleter",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="file_deleter",
            enable=payload.can_delete_files,
        )
    # 目录模板方案 §4.3:第 3 个 flag 同款 tri-state + 审计 {old,new}
    folder_tmpl_old: bool | None = None
    if payload.can_manage_folder_templates is not None:
        folder_tmpl_old = group_id in await _read_flag_group_ids(
            permissions, db, "folder_template_manager",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="folder_template_manager",
            enable=payload.can_manage_folder_templates,
        )
    # 艺人账号内嵌方案 §4.3:第 4 个 flag 同款 tri-state + 审计 {old,new}
    artist_old: bool | None = None
    if payload.can_create_artist_account is not None:
        artist_old = group_id in await _read_flag_group_ids(
            permissions, db, "artist_account_creator",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="artist_account_creator",
            enable=payload.can_create_artist_account,
        )
    # 2026-11-06 统计面板方案 §3.3:三 flag 同款 tri-state + 审计 {old,new}
    # (父 can_view_stats 与两子 can_view_usage/upload_stats 后端不做跨字段级联
    # 校验,一致性靠 UI 级联 + 守门合取,方案 §3.3)
    stats_old: bool | None = None
    if payload.can_view_stats is not None:
        stats_old = group_id in await _read_flag_group_ids(permissions, db, "stats_viewer")
        await _sync_group_org_flag(
            permissions, db, group_id, relation="stats_viewer",
            enable=payload.can_view_stats,
        )
    usage_stats_old: bool | None = None
    if payload.can_view_usage_stats is not None:
        usage_stats_old = group_id in await _read_flag_group_ids(
            permissions, db, "usage_stats_viewer",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="usage_stats_viewer",
            enable=payload.can_view_usage_stats,
        )
    upload_stats_old: bool | None = None
    if payload.can_view_upload_stats is not None:
        upload_stats_old = group_id in await _read_flag_group_ids(
            permissions, db, "upload_stats_viewer",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="upload_stats_viewer",
            enable=payload.can_view_upload_stats,
        )
    # 2026-12-24 项目重复文件清理方案 §5.4:duplicate_cleaner 同款 tri-state + 审计 {old,new}
    dup_cleaner_old: bool | None = None
    if payload.can_clean_duplicates is not None:
        dup_cleaner_old = group_id in await _read_flag_group_ids(
            permissions, db, "duplicate_cleaner",
        )
        await _sync_group_org_flag(
            permissions, db, group_id, relation="duplicate_cleaner",
            enable=payload.can_clean_duplicates,
        )
    details: dict[str, object] = {"group_id": str(group_id), "name": g.name}
    if payload.can_create_project is not None:
        details["can_create_project"] = payload.can_create_project
    if payload.can_delete_project is not None and payload.can_delete_project != deleter_old:
        details["can_delete_project"] = {"old": deleter_old,
                                         "new": payload.can_delete_project}
    if (
        payload.can_delete_files is not None
        and payload.can_delete_files != file_deleter_old
    ):
        details["can_delete_files"] = {"old": file_deleter_old,
                                       "new": payload.can_delete_files}
    if (
        payload.can_manage_folder_templates is not None
        and payload.can_manage_folder_templates != folder_tmpl_old
    ):
        details["can_manage_folder_templates"] = {"old": folder_tmpl_old,
                                                  "new": payload.can_manage_folder_templates}
    if (
        payload.can_create_artist_account is not None
        and payload.can_create_artist_account != artist_old
    ):
        details["can_create_artist_account"] = {"old": artist_old,
                                                "new": payload.can_create_artist_account}
    if payload.can_view_stats is not None and payload.can_view_stats != stats_old:
        details["can_view_stats"] = {"old": stats_old,
                                     "new": payload.can_view_stats}
    if (
        payload.can_view_usage_stats is not None
        and payload.can_view_usage_stats != usage_stats_old
    ):
        details["can_view_usage_stats"] = {"old": usage_stats_old,
                                           "new": payload.can_view_usage_stats}
    if (
        payload.can_view_upload_stats is not None
        and payload.can_view_upload_stats != upload_stats_old
    ):
        details["can_view_upload_stats"] = {"old": upload_stats_old,
                                            "new": payload.can_view_upload_stats}
    if (
        payload.can_clean_duplicates is not None
        and payload.can_clean_duplicates != dup_cleaner_old
    ):
        details["can_clean_duplicates"] = {"old": dup_cleaner_old,
                                           "new": payload.can_clean_duplicates}
    if payload.user_create_group_ids is not None:
        # F12:授权变更落审计 diff(仿 user_updated 的 groups_added 结构);
        # 传 [] 时 added=[]、removed=旧授权清单(撤销授权可追溯)
        details["user_create_group_ids_added"] = grants_added
        details["user_create_group_ids_removed"] = grants_removed
    await audit.write(
        event_type="group_updated",
        actor_user_id=user.id,
        details=details,
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    # 响应 flag:入参带了按入参回填;没带(None = 不动)定向 read 真实态,
    # 免得仅改名 PATCH 的响应把已置位 flag 谎报成 False
    if payload.can_create_project is not None:
        out_creator = payload.can_create_project
    else:
        out_creator = group_id in await _read_flag_group_ids(permissions, db, "project_creator")
    if payload.can_delete_project is not None:
        out_deleter = payload.can_delete_project
    else:
        out_deleter = group_id in await _read_flag_group_ids(permissions, db, "project_deleter")
    if payload.can_delete_files is not None:
        out_file_deleter = payload.can_delete_files
    else:
        out_file_deleter = group_id in await _read_flag_group_ids(
            permissions, db, "file_deleter",
        )
    if payload.can_manage_folder_templates is not None:
        out_folder_tmpl = payload.can_manage_folder_templates
    else:
        out_folder_tmpl = group_id in await _read_flag_group_ids(
            permissions, db, "folder_template_manager",
        )
    if payload.can_create_artist_account is not None:
        out_artist = payload.can_create_artist_account
    else:
        out_artist = group_id in await _read_flag_group_ids(
            permissions, db, "artist_account_creator",
        )
    # 2026-11-06 统计面板方案 §3.3:三 flag 同款「入参带按入参 / 没带读真实态」
    if payload.can_view_stats is not None:
        out_stats = payload.can_view_stats
    else:
        out_stats = group_id in await _read_flag_group_ids(permissions, db, "stats_viewer")
    if payload.can_view_usage_stats is not None:
        out_usage_stats = payload.can_view_usage_stats
    else:
        out_usage_stats = group_id in await _read_flag_group_ids(
            permissions, db, "usage_stats_viewer",
        )
    if payload.can_view_upload_stats is not None:
        out_upload_stats = payload.can_view_upload_stats
    else:
        out_upload_stats = group_id in await _read_flag_group_ids(
            permissions, db, "upload_stats_viewer",
        )
    # 2026-12-24 项目重复文件清理方案 §5.4:第 9 个 flag 同款「入参带按入参 / 没带读真实态」
    if payload.can_clean_duplicates is not None:
        out_dup_cleaner = payload.can_clean_duplicates
    else:
        out_dup_cleaner = group_id in await _read_flag_group_ids(
            permissions, db, "duplicate_cleaner",
        )
    cnt = (await db.execute(
        select(func.count()).select_from(GroupMembership)
        .where(GroupMembership.group_id == group_id)
    )).scalar_one()
    # 授权出参读 DB 真实态(与组列表口径一致,ids/names 同序按目标组名排序)
    out_grant_pairs = (await _read_user_create_grants(db, group_id=group_id)).get(
        group_id, [],
    )
    return DirectoryGroupOut(
        id=g.id, name=g.name, description=g.description,
        member_count=cnt, created_at=g.created_at,
        can_create_project=out_creator,
        can_delete_project=out_deleter,
        can_delete_files=out_file_deleter,
        can_manage_folder_templates=out_folder_tmpl,
        can_create_artist_account=out_artist,
        can_view_stats=out_stats,
        can_view_usage_stats=out_usage_stats,
        can_view_upload_stats=out_upload_stats,
        can_clean_duplicates=out_dup_cleaner,
        user_create_group_ids=[t for t, _n in out_grant_pairs],
        user_create_group_names=[n for _t, n in out_grant_pairs],
    )


@router.delete("/groups/{group_id}")
async def delete_directory_group(
    group_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> dict[str, object]:
    """删组:清 group_memberships + group#member tuple。

    组作为 subject 出现在 project/folder 上的引用(group:<id>#member)按
    department 处理惯例(ADR-0007:存量 tuple 保留原样)不回收。
    """
    g = await db.get(Group, group_id)
    if g is None:
        raise HTTPException(404, f"group not found:{group_id}")
    name = g.name

    # 顺手删 organization 上组级 flag tuple(project_creator / project_deleter /
    # file_deleter / folder_template_manager / artist_account_creator /
    # stats_viewer / usage_stats_viewer / upload_stats_viewer,§2.2/F6.2/
    # §4.3/艺人账号内嵌方案 §4.3/2026-10-16 组删除授权/2026-11-06 统计面板方案
    # §3.3;尽力而为,remove_org_relation 幂等吞 not_exists,组本就未置位时静默 no-op)
    try:
        org = await get_default_organization(db)
        if org:
            _, tenant_key = org
            subject = fmt_subject("group", str(group_id))
            for relation in ("project_creator", "project_deleter", "file_deleter",
                             "folder_template_manager", "artist_account_creator",
                             "stats_viewer", "usage_stats_viewer", "upload_stats_viewer"):
                await permissions.remove_org_relation(
                    organization_tenant_key=tenant_key,
                    subject=subject,
                    relation=relation,
                )
    except Exception as e:  # noqa: BLE001
        log.warning("delete group org flag tuple fail group=%s err=%s", group_id, e)

    # OpenFGA member tuples(尽力而为,不阻塞 DB 删除)
    try:
        tuples = await permissions.list_group_member_tuples(str(group_id))
        for t_user, t_rel, t_obj in tuples:
            try:
                await permissions._client.write(
                    ClientWriteRequest(
                        deletes=[ClientTuple(user=t_user, relation=t_rel, object=t_obj)]
                    )
                )
            except Exception:
                log.debug("group tuple delete tolerate %s %s %s", t_user, t_rel, t_obj)
    except Exception as e:
        log.warning("delete group tuple cleanup fail group=%s err=%s", group_id, e)

    await db.execute(delete(GroupMembership).where(GroupMembership.group_id == group_id))
    await db.delete(g)
    await db.commit()
    await audit.write(
        event_type="group_deleted",
        actor_user_id=user.id,
        details={"group_id": str(group_id), "name": name},
        request_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    log.info("group deleted id=%s name=%s by admin=%s", group_id, name, user.id)
    return {"ok": True, "group_id": str(group_id)}


@router.get("/groups/{group_id}/members", response_model=list[GroupMemberOut])
async def list_group_members(
    group_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
) -> list[GroupMemberOut]:
    """组内成员列表。"""
    _ = user.id
    g = await db.get(Group, group_id)
    if g is None:
        raise HTTPException(404, f"group not found:{group_id}")
    stmt = (
        select(User)
        .join(GroupMembership, GroupMembership.user_id == User.id)
        .where(GroupMembership.group_id == group_id)
        .order_by(User.name)
    )
    res = await db.execute(stmt)
    return [
        GroupMemberOut(
            user_id=u.id, username=u.username, name=u.name,
            email=u.email, is_active=u.is_active,
        )
        for u in res.scalars().all()
    ]


@router.post("/groups/{group_id}/members", response_model=GroupMemberOut, status_code=201)
async def add_group_member(
    group_id: uuid.UUID,
    payload: GroupMemberAddIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
    ctx: dict = Depends(get_request_context),  # type: ignore[type-arg]  # noqa: B008  FastAPI DI,repo 全量同款
) -> GroupMemberOut:
    """加成员:写 group_memberships 行 + group:<id>#member tuple(立即生效)。"""
    g = await db.get(Group, group_id)
    if g is None:
        raise HTTPException(404, f"group not found:{group_id}")
    target = await db.get(User, payload.user_id)
    if target is None:
        raise HTTPException(404, f"user not found:{payload.user_id}")
    if not target.is_active:
        raise HTTPException(400, "用户已禁用,不能加入组")

    exists = await db.execute(
        select(GroupMembership).where(
            GroupMembership.group_id == group_id,
            GroupMembership.user_id == payload.user_id,
        )
    )
    if exists.scalar_one_or_none() is not None:
        raise HTTPException(409, "用户已在组中")

    await add_user_to_group_audited(
        db=db, permissions=permissions, audit=audit,
        actor_user_id=user.id, group=g, user=target, ctx=ctx,
    )
    log.info("group member added group=%s user=%s by admin=%s",
             group_id, payload.user_id, user.id)
    return GroupMemberOut(
        user_id=target.id, username=target.username, name=target.name,
        email=target.email, is_active=target.is_active,
    )


@router.delete("/groups/{group_id}/members/{user_id}")
async def remove_group_member(
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_system_admin),
    permissions: PermissionsService = Depends(get_permissions),
    audit: AuditService = Depends(get_audit),
) -> dict[str, object]:
    """移除成员:删 group_memberships 行 + group:<id>#member tuple。"""
    g = await db.get(Group, group_id)
    if g is None:
        raise HTTPException(404, f"group not found:{group_id}")
    exists = await db.execute(
        select(GroupMembership).where(
            GroupMembership.group_id == group_id,
            GroupMembership.user_id == user_id,
        )
    )
    if exists.scalar_one_or_none() is None:
        raise HTTPException(404, "用户不在组中")

    target = await db.get(User, user_id)
    await _remove_membership(
        db=db, permissions=permissions, audit=audit, request=request,
        actor_user_id=user.id, group=g, user=target,
    )
    log.info("group member removed group=%s user=%s by admin=%s",
             group_id, user_id, user.id)
    return {"ok": True, "group_id": str(group_id), "user_id": str(user_id)}
