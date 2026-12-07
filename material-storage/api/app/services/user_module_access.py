"""用户模块访问判定(user-delegation,2026-11-15)— 唯一访问判定入口。

把「谁可以用管理后台用户模块」收敛为单一实现,防 directory.py 四端点
(GET /users、POST /users、GET /users/{id}、POST /users/{id}/reset-password)
各自手写口径漂移:

  - 系统 admin:default org 解析 + perms.is_org_admin(照 deps.require_system_admin
    的口径)→ 直通,allowed_group_ids 恒为空集(不限制);
  - 非 admin:一条 SQL join group_memberships 查 user_create_grants 目标组集合
    ——集合非空 = 被授权(granted),新建用户时 group_ids 必须 ⊆ 该集合(F7)。

不抛 HTTPException:granted 判定返回数据,403/422 的文案与错误码由路由层决定
(与 deps.require_* 守门在 dep 层抛 403 的惯例不同,本服务供「守门 + 数据过滤」
两用,调用方还要拿 allowed_group_ids 做列表过滤/建号校验)。

2026-12-07 member-claim 方案 §4.1.2 增认领判定三件套:resolve_claimable_creator_ids
(白名单登录名 → user_id 集合)+ ClaimDecision/evaluate_claim_status(认领资格
三态)——搜索(GET /users/claimable)与写(POST /users/{id}/claim)共用同一判定,
防读写口径漂移;ClaimStatus Literal 定义在本层,app/models 反向 import
(照 ProjectRole 惯例,models→services 无循环依赖)。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tables import GroupMembership, User, UserCreateGrant
from app.services.org import get_default_organization
from app.services.permissions import PermissionsService
from app.settings import Settings


@dataclass(frozen=True)
class UserModuleAccess:
    """resolve 结果:admin 直通(集合空但 granted);非 admin 按目标组集合判定。"""

    is_system_admin: bool
    # 非 admin = 授权目标组集合(新建用户 group_ids 的允许域);admin 恒为空集(不限制)
    allowed_group_ids: frozenset[uuid.UUID]

    @property
    def granted(self) -> bool:
        """是否开放用户模块:admin 直通;非 admin = 目标组集合非空(方案 D1)。"""
        return self.is_system_admin or bool(self.allowed_group_ids)


async def resolve_user_module_access(
    db: AsyncSession,
    permissions: PermissionsService,
    user_id: uuid.UUID,
) -> UserModuleAccess:
    """解析 user 的用户模块访问态(见模块 docstring;判定唯一入口,勿在路由复写)。"""
    org = await get_default_organization(db)
    if org is not None:
        _org_id, tenant_key = org
        if await permissions.is_org_admin(
            user_id=str(user_id), organization_tenant_key=tenant_key,
        ):
            return UserModuleAccess(is_system_admin=True, allowed_group_ids=frozenset())
    # 非 admin:一条 SQL 出目标组集合(B 组成员 ∩ 授权行;目标组被删由 FK CASCADE
    # 保证无孤儿行,无须再验存在)
    res = await db.execute(
        select(UserCreateGrant.target_group_id)
        .join(GroupMembership, GroupMembership.group_id == UserCreateGrant.group_id)
        .where(GroupMembership.user_id == user_id)
        .distinct()
    )
    allowed: frozenset[uuid.UUID] = frozenset(res.scalars().all())
    return UserModuleAccess(is_system_admin=False, allowed_group_ids=allowed)


# ─── 成员认领判定(member-claim 方案 §4.1.2/§4.1.3)────────────────────────────
ClaimStatus = Literal["claimable", "ineligible", "already_claimed"]


@dataclass(frozen=True)
class ClaimDecision:
    """evaluate_claim_status 结果:三态 status + ASCII reason(前端中文映射,照
    AssetBatchMoveSkipOut 的 reason 枚举惯例);路由层只按 status 分支转
    403/409/200,reason 供日志与排查定位。"""

    status: ClaimStatus
    reason: str


async def resolve_claimable_creator_ids(
    db: AsyncSession,
    settings: Settings,
) -> frozenset[uuid.UUID]:
    """解析可认领创建人白名单为 users.id 集合(lower 登录名 IN 匹配,方案 §4.1.2)。

    严禁 scalar_one_or_none:库内存量存在 evan/Evan 大小写共存对(方案 §2.2
    陷阱 2),同名多行是预期态,IN 一把查回全集;不硬编码 UUID(多环境不一致)。
    白名单解析为空 = 功能关闭(恒空集,搜索全 ineligible)。
    """
    usernames = settings.claimable_creator_username_list
    if not usernames:
        return frozenset()
    res = await db.execute(
        select(User.id).where(func.lower(User.username).in_(usernames))
    )
    return frozenset(res.scalars().all())


def evaluate_claim_status(
    *,
    operator_id: uuid.UUID,
    access: UserModuleAccess,
    target: User,
    target_group_ids: set[uuid.UUID],
    target_is_admin: bool,
    claimable_creator_ids: frozenset[uuid.UUID],
) -> ClaimDecision:
    """认领资格判定(纯函数;优先级严格按方案 §4.1.3 mermaid,勿调序):

    规则 1(严格先于规则 2):
      ①目标=操作者本人 或 目标是系统管理员 → ineligible(§2.2 陷阱 1:防组长
        认领管理员账号后停用/重置其密码);
      ②操作者是系统 admin → 跳过组校验(allowed_group_ids 空集=「不限制」,
        陷阱 3:不可拿空集做子集校验);
      ③非 admin:目标无组 → ineligible(D1 空集是任意集合子集的越权口);
        目标组 ⊄ 授权目标组 → ineligible(含任一越权组)。
    规则 2:
      ④创建人判定:created_by ∈ 可认领池且非本人名下 → claimable;
        created_by IS NULL → ineligible(D2 无源不开放);其余(已被他人认领 /
        已在自己名下,含 Evan 对自建账号的幂等点击,§4.1.3)→ already_claimed。
    """
    if target.id == operator_id or target_is_admin:
        return ClaimDecision(status="ineligible", reason="self_or_admin")
    if not access.is_system_admin:
        if not target_group_ids:
            return ClaimDecision(status="ineligible", reason="no_group")
        if not target_group_ids <= set(access.allowed_group_ids):
            return ClaimDecision(status="ineligible", reason="group_not_allowed")
    if target.created_by is None:
        return ClaimDecision(status="ineligible", reason="no_source_creator")
    if target.created_by in claimable_creator_ids and target.created_by != operator_id:
        return ClaimDecision(status="claimable", reason="ok")
    return ClaimDecision(status="already_claimed", reason="claimed")
