# 用户模块「认领成员」+ 管理员修改创建人 + PC 审计事件中文搜索 实施方案

- 日期：2026-12-07
- 类型：方案调研与技术设计（不动代码）
- 状态：**已定稿**（D1–D7 决策已确认，见 §7；待指令启动开发）
- 前置方案：`docs/qdev/2026-11-15-user-delegation.md`（用户模块组级授权开放 + §13 非管理员停用/编辑自建用户）
- 涉及端：后端（`material-storage/api`）+ PC 端（`material-storage/web`）+ APP 端（`material-storage/app`）

---

## 1. 背景与目标

当前系统已落地用户模块组级授权（`user-delegation`）：被授权的【组长】等非管理员角色只能查看、编辑、停用/启用、重置密码**自己创建的账号**（`users.created_by == 当前用户`）。由于历史上大量成员账号均由系统管理员【Evan】创建，当这些成员离职时，对应组长无法在列表中看到并停用其账号，只能找管理员代操作。

本次改动目标（四项）：

1. **【认领成员】功能（后端 + PC + APP）**：在「用户」模块新增【认领成员】操作，操作权限复用【用户模块（可新建用户）】权限。组长可通过登录名/姓名模糊搜索，按用户组授权范围与当前创建人状态校验后，将 Evan 创建的组内成员认领至自己名下（变更 `users.created_by` 为当前用户），从而立即获得查看/编辑/停用/重置密码权限。
2. **管理员修改【创建人】（后端 + PC + APP）**：系统管理员编辑用户时，展示当前创建人并允许重新指定创建人；非管理员完全不展示该字段，且后端强拦截。
3. **审计日志全覆盖（后端 + PC + APP）**：认领成员与管理员修改创建人全部写入审计日志，并在 PC 端/APP 端审计展示中补齐事件类型和详情字段的中文映射。
4. **PC 端【审计】事件类型支持搜索中文（PC）**：修复 PC 端审计过滤栏「事件类型」下拉框输入中文无法匹配的问题。

---

## 2. 现状调研结论与关键风险点（基于当前代码核实）

### 2.1 代码现状坐标

| 域 | 关键文件 | 当前实现要点 |
|---|---|---|
| 后端权限判定 | `api/app/services/user_module_access.py` | `resolve_user_module_access()` 为唯一入口：系统 admin 返回 `is_system_admin=True, allowed_group_ids=frozenset()`；非 admin 查 `user_create_grants ⋈ group_memberships` 得目标组集合，`granted = is_system_admin or bool(allowed_group_ids)`。 |
| 后端用户管理 | `api/app/routers/directory.py` | 路由挂载在 `/api/v1/admin/directory`；7 端点（list / create / detail / PATCH / disable / enable / reset-password）已走弱门 `access.granted` + 非 admin 按 `created_by == user.id` 约束；`unlock` 仅 admin。 |
| 后端数据模型 | `api/app/db/tables.py`、`api/app/models/__init__.py` | `users.created_by` 列（`UUID NULL FK users.id ON DELETE SET NULL`）与 `user_create_grants` 表已在迁移 `20261115_0021` 建成。**注意**：`DirectoryUserOut` 当前只返回 `created_by_name`，**未返回 `created_by` UUID**。 |
| 后端选人接口 | `api/app/routers/users.py` | `GET /api/v1/users?q=&limit=` 返回活跃用户 `UserBrief`（`require_admin_or_project_creator`），供 PC `UserPicker` 与 APP `UserPickerField` 复用。 |
| 后端审计 | `api/app/routers/admin.py`、`api/app/services/audit.py` | `audit.write()` 独立 session 自动 commit（须在主事务 `db.commit()` 后调用）；`admin.py` 的 `_AUDIT_USER_KEYS` 白名单用于自动反查 `resolved_names`。 |
| PC 端用户页 | `web/src/pages/AdminUsersPage.tsx` | 弱门 `me.is_user_manager ?? me.is_system_admin`；`UsersHeader` 右上角现有「新建用户」按钮；`EditUserModal` 用 `isDelegated = !!me && me.is_system_admin === false` 区分管理员与组长。 |
| APP 端用户页 | `app/lib/features/admin/admin_users_page.dart`、`user_edit_sheet.dart` | `PageHeader.actions` 现有新建用户图标钮；`_EditUserSheet` 用 `_restricted = !(session.me?.isSystemAdmin ?? false)` 区分管理员与组长，已有成熟单选组件 `UserPickerField`。 |
| PC 端审计搜索 | `web/src/pages/AdminAuditPage.tsx:247-258` | **已定位根因**：事件类型 `<Select showSearch>` 未设 `optionFilterProp="label"` 或自定义 `filterOption`，antd 默认按 `value`（英文 token 如 `user_created`）过滤，导致搜中文必然无结果（对比同文件第 277 行项目筛选就配了 `optionFilterProp="label"`）。另外点击 `allowClear` 时 `v` 为 `undefined`，`setFilters` 未做 `v ?? ''` 兜底。 |
| APP 端审计搜索 | `app/lib/features/admin/audit_filter_bar.dart:198`、`picker_sheet.dart:84` | App 端事件类型使用 `showPickerSheet`，默认按 `labelOf(item)`（即中文 `auditEventLabel`）忽略大小写包含匹配，**已天然支持中文搜索**；本次只需在 `audit_labels.dart` 补新事件映射。 |

### 2.2 调研发现的 6 个关键技术/安全陷阱

1. **空集子集越权漏洞（高危）**：数学上空集是任意集合的子集（`∅ ⊆ allowed_group_ids` 为 `True`）。若某系统管理员（如 Evan 或其他 org admin）未加入任何业务用户组，直接用 `target_group_ids <= access.allowed_group_ids` 校验会判定通过，导致普通组长可能认领管理员账号并停用/重置管理员密码！同样，目标用户是操作者本人时也不可自认领。**必须在后端显式禁止认领系统管理员账号及本人账号**，并明确「无组普通用户」的认领策略（见 §7 D1）。
2. **「创建人为 Evan」的识别与存量大小写共存坑**：`directory.py:255` 与 `user_provisioning.py:116` 注明库内存在历史 `evan`/`Evan` 大小写共存对（不可用 `scalar_one_or_none()`）；且不同环境（local/dev/prod）Evan 的 UUID 不一致、历史无 `user_created` 审计日志的老账号 `created_by` 为 `NULL`。不应在开源代码里硬编码 UUID，应通过 `Settings` 环境变量配置可认领创建人集合（见 §4.1.2 与 §7 D2）。
3. **系统管理员 `allowed_group_ids` 为空集**：`resolve_user_module_access()` 对 `is_system_admin=True` 返回空集合 `frozenset()` 代表「不限制」。认领逻辑中若允许管理员使用，规则 1 必须对 `access.is_system_admin` 短路放行，不可拿空集做子集校验。
4. **FastAPI 路径匹配顺序**：`directory.py` 已有 `GET /users/{user_id}`，新增 `GET /users/claimable` 必须声明在 `/users/{user_id}` **之前**，否则会被路由当成 UUID 参数报错 `422`。
5. **并发认领竞态（TOCTOU）**：两位组长同时搜到同一名 Evan 创建的成员并点击确认时，若采用普通「先查后改」，后者会覆盖前者造成静默抢夺。后端认领接口须使用行锁（`SELECT ... FOR UPDATE`）或条件更新（CAS），并在已被他人抢先认领时返回 `409 Conflict` + 最新创建人姓名。
6. **PC 端 `UserPicker` 回显裸 UUID 坑**：`UserPicker` 仅预拉前 20 条活跃用户（`GET /api/v1/users?q=&limit=20`）。在管理员编辑用户弹窗中，若当前创建人不在前 20 条（或已停用），未通过 `preset` 注入其 `{id, name}` 时，Select 输入框会直接显示一串 UUID。

---

## 3. 功能点明细与验收标准

| # | 功能点 | 涉及端 | 验收标准 |
|---|---|---|---|
| F1 | 认领成员入口与权限 | Web / App | 具备用户模块访问权限（`is_user_manager ?? is_system_admin`）的用户在「用户」页顶部可见【认领成员】入口；无权限者不可见，直接调后端接口返回 `403`。 |
| F2 | 认领成员模糊搜索 | Web / App / API | 点击【认领成员】打开弹窗/弹层，输入登录名或姓名关键词，点击「查询」（或回车）后展示匹配结果；空关键词不允许查询；仅按 `username` / `name` 模糊匹配，返回条数受上限控制（默认 20，最大 50）。 |
| F3 | 规则 1：用户组越权不可认领 | Web / App / API | 成员无任何用户组（D1 已拍板禁止）、所属用户组含任一非当前用户【新建时可选择的用户组】配置内的组、或目标为系统管理员 / 操作者本人时，该行置灰禁用，显示「你无法认领该成员」；规则 1 优先于规则 2，且不回显创建人（D7）。 |
| F4 | 规则 2：创建人非 Evan 已被认领 | Web / App / API | 通过规则 1 后，若成员当前创建人不在可认领来源池（非 Evan），该行置灰禁用，显示「该成员已被认领」并展示当前所属创建人姓名。 |
| F5 | 规则 3：确认认领与归属变更 | Web / App / API | 可认领成员点击后弹出二次确认弹窗；确认后调认领接口将 `users.created_by` 变更为当前用户，弹成功提示，主列表自动刷新出现该成员（可直接停用/编辑/重置密码），弹窗内该行同步刷新为已认领态。 |
| F6 | 认领并发冲突保护 | API / Web / App | 两人并发认领同一成员时，仅先提交者成功，后者收到 `409` 并提示「该成员已被 XXX 认领」，同时刷新搜索结果。 |
| F7 | 管理员编辑回显与修改创建人 | API / Web / App | 系统管理员打开编辑用户弹窗时，展示「创建人」选择器（回显当前创建人姓名，未设显示空占位），支持搜索并修改为其他有效用户；非管理员不展示该字段；非管理员手拼 `created_by` 调 PATCH 接口返回 `403`。 |
| F8 | 认领操作审计日志 | API / Web / App | 认领成功后写入 `user_claimed` 审计事件，记录被认领用户及原/新创建人 ID 与姓名；PC/APP 审计页可按「成员认领」筛选，展开后中文化展示详情并补名。 |
| F9 | 修改创建人审计日志 | API / Web / App | 管理员修改创建人时，审计日志记录 `created_by` 的 `old` / `new`（含 ID 与姓名）；未改动创建人时不产生冗余 diff。 |
| F10 | PC 审计事件类型中文搜索 | Web | PC 端【审计】页「事件类型」下拉框输入中文（如「认领」「创建」「停用」「登录」）可实时模糊筛选命中对应事件，且仍兼容输入英文 event_type（如 `user_claimed`、`upload`）；点击清除按钮恢复全部。 |

---

## 4. 详细技术方案

### 4.1 后端设计（`material-storage/api`）

#### 4.1.1 基础设施变更评估

- **数据库迁移**：**无需新迁移**（`users.created_by` 与 `user_create_grants` 已于 `20261115_0021` 存在）。
- **OpenFGA Model**：**零改动**（认领和改创建人仅变更关系表 `users.created_by`，不改变用户所属组及 FGA tuple）。
- **`GET /api/v1/auth/me`**：**零改动**（复用既有 `is_user_manager`、`is_system_admin`、`user_create_groups`）。

#### 4.1.2 可认领创建人配置（`app/settings.py` + `app/services/user_module_access.py`）

在 `Settings` 中新增两个环境变量配置项（不硬编码具体 UUID，避免开源仓库与多环境不一致）：

```python
# ─── 成员认领来源配置 ────────────────────────────────────────────────────
# 允许被组长认领的「原创建人」登录名白名单(逗号分隔,忽略大小写,默认 "evan")。
# 按 func.lower(User.username).in_(...) 查出对应 user_id 集合(兼容存量 evan/Evan
# 大小写共存对,严禁 scalar_one_or_none)。
# D2 已拍板:created_by IS NULL 的无源历史账号不开放认领,只认白名单内创建人。
claimable_creator_usernames: str = Field(
    "evan",
    description="逗号分隔的登录名列表(忽略大小写);其创建的账号允许被授权组长认领",
)
```

在 `app/services/user_module_access.py` 中新增统一判定服务（**搜索接口与认领写接口共用同一判定函数，防止前后端/读写口径漂移**）：

- `resolve_claimable_creator_ids(db: AsyncSession, settings: Settings) -> frozenset[uuid.UUID]`：按 `func.lower(User.username).in_(usernames)` 查询返回所有匹配的 `user.id` 集合。
- `evaluate_claim_status(...) -> ClaimDecision`：输入操作者 `user_id`、`access: UserModuleAccess`、目标用户 `target: User`、目标所属组 `target_group_ids: set[uuid.UUID]`、目标是否为系统管理员 `target_is_admin: bool`、可认领创建人 ID 集合 `claimable_creator_ids`。

#### 4.1.3 认领状态判定规则与优先级

```mermaid
flowchart TD
    Start["待判定目标成员 target"] --> CheckSelf{"target.id == 当前用户<br/>或 target 是系统管理员?"}
    CheckSelf -- 是 --> Ineligible["status = ineligible<br/>置灰：你无法认领该成员"]
    CheckSelf -- 否 --> CheckAdmin{"当前操作者是系统管理员?"}
    CheckAdmin -- 是 --> CheckCreator
    CheckAdmin -- 否 --> CheckEmpty{"target 所属组为空?<br/>(D1:禁止空组认领)"}
    CheckEmpty -- 是 --> Ineligible
    CheckEmpty -- 否 --> CheckSubset{"target_group_ids ⊆<br/>access.allowed_group_ids ?"}
    CheckSubset -- "否(含越权组)" --> Ineligible
    CheckSubset -- 是 --> CheckCreator{"target.created_by ∈ Evan 集合<br/>(且非当前用户本人)?"}
    CheckCreator -- 否 --> CheckNull{"target.created_by IS NULL?<br/>(D2:无源不开放)"}
    CheckNull -- 是 --> Ineligible
    CheckNull -- 否 --> AlreadyClaimed["status = already_claimed<br/>置灰：该成员已被认领<br/>展示当前创建人姓名"]
    CheckCreator -- 是 --> Claimable["status = claimable<br/>可点击 → 二次确认认领"]
```

说明：
- **规则 1 严格优先于规则 2**（对齐需求 1→2→3 顺序）：只要组越权/目标为系统管理员/本人，统一归为 `ineligible`（「你无法认领该成员」），且在 `ineligible` 状态下不返回 `created_by_name`（避免组长窥探高管或跨部门账号归属，见 D7）。
- **如何判断目标是否为系统管理员**：在搜索页（≤50 条）或单条认领时，通过 `permissions.is_org_admin(user_id=str(target.id), organization_tenant_key=tenant_key)` 检查（搜索结果批量 `asyncio.gather` 并发查，或 `permissions.list_users(object=f"organization:{tenant_key}", relation="admin")` 一次查出全部系统管理员 ID 集合——后者只需 **1 次 OpenFGA 请求**，性能远优于 N 次 check！）。
- **如果系统管理员本人是 Evan 且点击认领自己创建的账号**：因为 `target.created_by == user.id`，已在本人名下，直接归为 `already_claimed`（或 `ineligible`），避免无意义的自我重复认领和空审计日志。

#### 4.1.4 新增 API 接口定义（`api/app/routers/directory.py`）

> ⚠️ **路由声明顺序要求**：`GET /users/claimable` 必须写在 `GET /users/{user_id}` **之前**，避免 FastAPI 将字面量 `"claimable"` 解析为 `user_id: UUID` 导致 422。

##### 接口 1：`GET /api/v1/admin/directory/users/claimable`（认领成员模糊搜索）

- **守门**：`get_current_user` + `resolve_user_module_access`，`not access.granted` → `403 "无用户模块权限"`。
- **Query 参数**：
  - `q: str = Query(..., min_length=1, max_length=64, description="登录名或姓名模糊关键词(strip 后不能为空)")`
  - `limit: int = Query(20, ge=1, le=50)`
- **查询逻辑**：
  1. `term = q.strip()`，若为空抛 `422 "请输入登录名或姓名"`。
  2. 模糊条件：`or_(User.username.ilike(f"%{term}%"), User.name.ilike(f"%{term}%"))`（仅搜登录名与姓名，不搜 email/phone）。
  3. 排序：`User.is_active.desc(), User.name.asc(), User.id.asc()`，取前 `limit` 条（另查同条件 `total` 供前端提示「结果过多请精确关键词」）。
  4. 批量一次查出命中用户的所属组（`GroupMembership ⋈ Group`，无 N+1）、创建人姓名（`User.id IN creator_ids`，无 N+1）、系统管理员集合（1 次 OpenFGA）、Evan ID 集合（1 次 DB 查询）。
  5. 逐条调用 `evaluate_claim_status()` 计算最终状态。
- **响应模型 `ClaimableUsersOut`**：

```python
ClaimStatus = Literal["claimable", "ineligible", "already_claimed"]

class ClaimableUserItem(BaseModel):
    id: uuid.UUID
    username: str | None
    name: str
    is_active: bool
    group_names: list[str]            # 所属组名称列表(按组名排序,便于组长识别)
    claim_status: ClaimStatus         # 后端唯一真值:可认领 / 无法认领 / 已被认领
    # 仅 claim_status == "already_claimed" (或调用方为系统 admin) 时回显,
    # 避免 ineligible 时暴露越权账号的创建人信息
    created_by_name: str | None = None

class ClaimableUsersOut(BaseModel):
    items: list[ClaimableUserItem]
    total: int                        # 匹配总数(前端可用于提示「仅展示前 N 条,请输入更精确关键词」)
```

##### 接口 2：`POST /api/v1/admin/directory/users/{user_id}/claim`（执行认领）

- **守门**：`get_current_user` + `resolve_user_module_access`，`not access.granted` → `403 "无用户模块权限"`。
- **并发与事务执行流程**：
  1. 在事务内用行锁加载目标用户：`SELECT ... FROM users WHERE id = :user_id FOR UPDATE`。
  2. 不存在 → `404 f"user_not_found:{user_id}"`。
  3. 查询目标用户当前所属组 `target_group_ids`、校验 `target_is_admin`、获取 `claimable_creator_ids`。
  4. 调用同一个 `evaluate_claim_status()` 校验：
     - `ineligible` → 抛 `403 "你无法认领该成员"`（组越权 / 系统管理员 / 本人 / 无源不可认领）。
     - `already_claimed` → 查询最新创建人姓名，抛 `409 f"该成员已被认领(当前创建人:{current_creator_name})"`（天然覆盖并发抢占场景！）。
  5. 记录 `old_created_by = target.created_by` 与 `old_created_by_name`；更新 `target.created_by = user.id`，执行 `await db.commit()`。
  6. 主事务提交成功后，调用 `await audit.write(event_type="user_claimed", ...)` 写审计日志。
- **响应**：返回更新后的 `DirectoryUserOut`（含新的 `created_by` 与 `created_by_name`）。

#### 4.1.5 既有接口扩展（管理员编辑修改创建人）

1. **出参扩展（`api/app/models/__init__.py` & `directory.py`）**：
   - `DirectoryUserOut` 新增字段：`created_by: uuid.UUID | None = None`（`DirectoryUserDetailOut` 与 `UserCreateOut` 继承自它，自动带出）。
   - `list_directory_users` / `create_directory_user` / `get_directory_user` / `update_directory_user` 均填充 `created_by=target.created_by`。
2. **入参扩展（`UserUpdateIn`）**：
   - 新增：`created_by: uuid.UUID | None = None`。
3. **路由处理（`PATCH /api/v1/admin/directory/users/{user_id}`）**：
   - 判断 `"created_by" in payload.model_fields_set`（未传 = 不动，完全向后兼容）：
     - 若 `not access.is_system_admin` → 立即抛 `403 "仅系统管理员可修改账号创建人"`（即使传的值与原值相同也直接拒，杜绝非管理员绕过前端探测/篡改）。
     - 若 `payload.created_by is None` → 按 D5 决策，默认抛 `422 "创建人不能为空"`（不允许清空为 null）。
     - 若 `payload.created_by != target.created_by`（实际发生变更时才校验新创建人）：
       - `payload.created_by == target.id` → 抛 `422 "不能将账号创建人设为该用户本人"`。
       - 查 `new_creator = await db.get(User, payload.created_by)`：
         - 不存在 → 抛 `422 f"invalid_created_by:创建人不存在({payload.created_by})"`。
         - 已停用（`not new_creator.is_active`）→ 抛 `422 "不能将已停用用户设为创建人"`（见 D5）。
       - 查 `old_creator_name`（若原 `target.created_by` 非空），记录到 `changes["created_by"]`，并赋值 `target.created_by = payload.created_by`。
   - **重要**：所有校验（组 id 校验 + `created_by` 校验）全部放在 `await db.commit()` 之前，保持整次 PATCH 的原子性！

#### 4.1.6 审计日志设计

1. **认领成员事件 — 新增 `event_type = "user_claimed"`**

```json
{
  "user_id": "被认领用户 UUID",
  "username": "被认领用户登录名",
  "name": "被认领用户姓名",
  "old_created_by": "原创建人 UUID 或 null",
  "old_created_by_name": "原创建人姓名或 null",
  "new_created_by": "认领人(当前用户) UUID",
  "new_created_by_name": "认领人姓名"
}
```

2. **管理员编辑修改创建人 — 记录于 `user_updated`**（与 `name` / `email` / `groups` 同结构）

```json
{
  "user_id": "目标用户 UUID",
  "username": "目标用户登录名",
  "changes": {
    "created_by": {
      "old": "原创建人 UUID 或 null",
      "new": "新创建人 UUID",
      "old_name": "原创建人姓名或 null",
      "new_name": "新创建人姓名"
    },
    "groups_added": [],
    "groups_removed": []
  }
}
```
> D6 已拍板：管理员修改创建人统一记入 `user_updated.details.changes.created_by`，不额外拆独立事件；认领成员单独记 `user_claimed`。

3. **审计详情补名白名单（`api/app/routers/admin.py`）**：
   - `_AUDIT_USER_KEYS` 由 `{"user_id", "sharer_user_id"}` 扩展为：
     `{"user_id", "sharer_user_id", "old_created_by", "new_created_by"}`
   - 这样即使 `old_created_by_name` 是历史快照，展开详情时 `old_created_by` / `new_created_by` 也能自动反查最新显示名并保留前 8 位 ID 供溯源。

---

### 4.2 PC 端设计（`material-storage/web`）

#### 4.2.1 类型与 Hooks（`src/api/types.ts`、`src/api/hooks.ts`）

- `types.ts`：
  - `DirectoryUser` 新增可选字段 `created_by?: string | null;`
  - `DirectoryUserUpdateIn` 新增可选字段 `created_by?: string;`
  - 新增 `ClaimStatus = 'claimable' | 'ineligible' | 'already_claimed'`、`ClaimableUserItem`、`ClaimableUsersOut`。
- `hooks.ts`：
  - 新增 `useClaimMember()` mutation：调 `POST /api/v1/admin/directory/users/${userId}/claim`，`onSuccess` 时 `invalidateQueries({ queryKey: ['directory-users'] })` 和 `['directory-user']`。
  - 认领搜索采用点击查询触发（`useMutation` 或手动触发的 `useQuery` + `submittedQ` 状态，避免每次敲字发请求，严格对齐「输入后点击查询」的交互流程）。

#### 4.2.2 【认领成员】按钮与弹窗（`src/pages/AdminUsersPage.tsx` + 独立组件 `src/components/ClaimMemberModal.tsx`）

- **单文件行数控制**：`AdminUsersPage.tsx` 当前已 585 行，因此将认领弹窗拆为独立组件 `web/src/components/ClaimMemberModal.tsx`（约 180 行），避免主页面继续膨胀。
- **入口按钮**：在 `UsersHeader` 右侧按钮区，与「新建用户」并列放置次按钮【认领成员】（图标 `UserCheck`），共享页面级 `is_user_manager ?? is_system_admin` 权限门（D4 已拍板：系统管理员也展示）。
- **弹窗交互流程**：
  1. 顶部搜索区：输入框（placeholder：「输入登录名或姓名进行模糊搜索」，支持回车触发）+ 主按钮【查询】（输入空白时禁用或轻提示）。
  2. 未查询初始态：展示简短引导文案（「输入成员登录名或姓名，点击查询查找可认领账号」）。
  3. 查询结果列表：
     - 若 `total > items.length`，顶部展示一行轻提示：「共匹配 {total} 人，当前展示前 {items.length} 条，请输入更精确的关键词缩小范围」。
     - 每行展示：姓名 + 登录名 + 启用/停用小标签 + 所属用户组标签列表 + 右侧状态/操作区：
       - `claimable`：正常可点击态（hover 高亮），右侧显示「认领」按钮（整行或按钮点击均触发二次确认）。
       - `ineligible`：整行置灰（`opacity: 0.55`, `cursor: not-allowed`），右侧显示提示文案「你无法认领该成员」。
       - `already_claimed`：整行置灰（`opacity: 0.55`, `cursor: not-allowed`），右侧显示「该成员已被认领」及「创建人：{created_by_name}」。
  4. 二次确认弹窗：使用 `App.useApp().modal.confirm(...)`：
     - 标题：`确认认领成员「${item.name}」？`
     - 内容：`登录名：${item.username ?? '—'}。认领成功后，该成员的创建人将变更为你，你将可以在用户列表中查看并管理（编辑/停用/重置密码）该账号。`
     - 确认按钮：「确认认领」，取消按钮：「取消」。
  5. 认领成功后：
     - `message.success(\`已成功认领 ${item.name}\`)`；
     - `useClaimMember` 自动刷新主页面用户列表；
     - 弹窗内重新触发一次当前关键词查询（或原地更新该行状态为 `already_claimed` + `created_by_name = me.name`），方便组长连续认领多个组员；
     - 若遇 `409`（被他人抢先认领），`message.warning(errorMessage(e))` 并自动重查刷新弹窗列表。
  6. 关闭弹窗时清空搜索框与上次结果，保证下次打开干净。

#### 4.2.3 管理员编辑用户修改【创建人】（`EditUserModal` in `AdminUsersPage.tsx`）

- 仅当 `!isDelegated`（即 `me?.is_system_admin === true`）时在 `EditUserModal` 中渲染「创建人」字段；非管理员**不渲染**。
- `Form` 的 `initialValues` 增加 `created_by: detail.created_by ?? undefined`。
- 复用现有 `UserPicker`（`multiple={false}`），并通过 `preset` 传入当前创建人：
  ```tsx
  const creatorPreset = detail.created_by
    ? [{
        id: detail.created_by,
        name: detail.created_by_name ?? '未知用户',
        username: null, email: null, open_id: null, union_id: null,
      }]
    : undefined;
  ```
  > 同时顺手把 `UserPicker.tsx:29` 的模块级 `let debounceTimer` 改为组件实例级 `useRef`，避免页面存在多个 `UserPicker` 实例时相互覆盖定时器。
- 提交体构造：
  ```ts
  const body: DirectoryUserUpdateIn = {
    name: v.name.trim(),
    email: v.email?.trim() || null,
    group_ids: (v.group_ids ?? []) as string[],
  };
  if (!isDelegated && v.created_by && v.created_by !== detail.created_by) {
    body.created_by = v.created_by;
  }
  ```
  - 未修改创建人时不传 `created_by`，避免原创建人为 `null` 或已停用时误触发后端校验。

#### 4.2.4 PC 端【审计】事件类型中文搜索优化 + 标签对齐

1. **`web/src/pages/AdminAuditPage.tsx`（第 247–258 行）**：
   - 将原 `<Select showSearch allowClear ... />` 升级为：
     ```tsx
     <Select
       value={filters.event_type}
       onChange={(v) => { setFilters({ ...filters, event_type: v ?? '' }); setPage(1); }}
       style={{ minWidth: 240 }}
       showSearch
       allowClear
       filterOption={(input, option) => {
         const kw = input.trim().toLowerCase();
         if (!kw) return true;
         const label = String(option?.label ?? '').toLowerCase();
         const val = String(option?.value ?? '').toLowerCase();
         return label.includes(kw) || val.includes(kw);
       }}
       placeholder="事件类型(支持中文/英文搜索)"
       options={EVENT_TYPES.map(t => ({
         value: t,
         label: t ? tlabel(t, EVENT_TYPE_LABEL) : '— 全部 —',
       }))}
     />
     ```
   - 效果：
     - 输入「认领」→ 命中 `成员认领 (user_claimed)`；
     - 输入「密码」→ 命中 `密码重置 / 修改密码 / 找回密码验证码拒发 / 手机号找回重置密码`；
     - 输入 `user_` → 仍可按英文 raw token 命中所有用户相关事件；
     - 点击清除按钮 → `v ?? ''` 稳定回到「— 全部 —」。
2. **标签与计数同步**：
   - `web/src/lib/labels.ts`：`EVENT_TYPE_LABEL` 新增 `user_claimed: '成员认领'`（同步更新头部计数注释：70 → 71 真实事件，74 → 75 键）。
   - `web/src/pages/AdminAuditPage.tsx`：
     - `EVENT_TYPES` 新增 `'user_claimed'`（同步计数注释：71 → 72 行）。
     - `DETAIL_KEY_LABEL` 补充：`created_by: '创建人'`、`old_created_by: '原创建人'`、`new_created_by: '新创建人'`、`old_created_by_name: '原创建人姓名'`、`new_created_by_name: '新创建人姓名'`、`old: '原值'`、`new: '新值'`。

---

### 4.3 APP 端设计（`material-storage/app`）

#### 4.3.1 模型与 API 封装

- `app/lib/models/admin_directory.dart`：
  - `DirectoryUser` / `DirectoryUserCreated` / `DirectoryUserDetail` 新增 `final String? createdBy;`（解析 `j['created_by'] as String?`）。
  - 新增 `ClaimStatus` 枚举（`claimable` / `ineligible` / `alreadyClaimed`）、`ClaimableUser`、`ClaimableUsersResult`。
- `app/lib/core/api/directory_api.dart`：
  - 新增 `searchClaimableUsers(String q, {int limit = 20})` → `GET /api/v1/admin/directory/users/claimable`。
  - 新增 `claimUser(String userId)` → `POST /api/v1/admin/directory/users/$userId/claim`。
  - `updateUser(...)` 新增可选参数 `String? createdBy`，非 null 时在 PATCH body 中携带 `'created_by': createdBy`。

#### 4.3.2 【认领成员】入口与弹层（`admin_users_page.dart` + 新建 `claim_member_sheet.dart`）

- **入口位置**：`AdminUsersPage` 的 `PageHeader.actions` 中，在现有「新建用户」按钮左侧增加「认领成员」按钮（图标 `Icons.how_to_reg_outlined`，tooltip `'认领成员'`；或带文字的轻按钮，避免双图标歧义）。
- **弹层结构（`showClaimMemberSheet(BuildContext context) -> Future<bool>`）**：
  - 使用项目统一 `showAppSheet` / `showModalBottomSheet(isScrollControlled: true, showDragHandle: true)` 形态，返回 `bool` 表示本次打开期间是否成功认领过至少 1 人（用于关闭后触发列表 `_reload()`）。
  - 顶部搜索行：`TextField`（输入登录名或姓名，`textInputAction: TextInputAction.search`，键盘回车触发查询）+ 显式 `FilledButton`【查询】。
  - 中部结果列表（可滚动，高度自适应并避让软键盘 `viewInsets.bottom`）：
    - 未查询时展示引导态；加载中展示骨架/转圈；无结果展示 `EmptyState('未找到匹配成员')`。
    - 结果每行卡片：
      - 左侧头像 + 姓名 + 登录名 + 所属用户组胶囊 + 启用/停用 `Badge`；
      - `claimable`：正常不透明，可点击，右侧展示操作标签/箭头「认领」；点击弹 `showAppConfirm(title: '确认认领 ${item.name}?', content: '认领成功后，该成员的创建人将变更为你。')`；确认后调 `directory.claimUser(item.id)` → `toast(..., ToastTone.success)` → 标记 `claimedAny = true` → 重新查询刷新弹层列表。
      - `ineligible`：整体降透明度（`Opacity(opacity: 0.48)`）不可点击，底部/右侧红色或灰态说明「你无法认领该成员」。
      - `alreadyClaimed`：整体降透明度不可点击，显示「该成员已被认领」+「创建人：${item.createdByName ?? '—'}」。
    - 遇到 `409` 等 `ApiException` 时直接 `toast(context, e.message, tone: ToastTone.error)` 并刷新列表。

#### 4.3.3 管理员编辑用户修改【创建人】（`app/lib/features/admin/user_edit_sheet.dart`）

- 仅在 `!_restricted`（即 `session.me?.isSystemAdmin == true`）时展示：
  - 状态：`List<UserBrief> _creator = const [];`
  - `_load()` 加载 `detail` 后，若 `detail.createdBy != null`，初始化 `_creator = [UserBrief(id: detail.createdBy!, name: detail.createdByName ?? '—')]`。
  - UI 复用既有 `UserPickerField`：
    ```dart
    if (!_restricted) ...[
      const SizedBox(height: 10),
      UserPickerField(
        value: _creator,
        multiple: false,
        label: '创建人',
        hint: '选择创建人',
        allowClear: false,
        onChanged: (v) => setState(() => _creator = v),
      ),
    ],
    ```
  - `_submit()` 时：
    ```dart
    final nextCreatorId = (!_restricted && _creator.isNotEmpty) ? _creator.first.id : null;
    final changedCreatorId =
        (nextCreatorId != null && nextCreatorId != _detail?.createdBy) ? nextCreatorId : null;
    ```
    仅当 `changedCreatorId != null` 时传给 `directory.updateUser(..., createdBy: changedCreatorId)`。

#### 4.3.4 APP 审计标签同步（`app/lib/features/admin/audit_labels.dart`）

- `kAuditEventTypes` 增加 `'user_claimed'`（注释 71 → 72）。
- `kAuditEventLabels` 增加 `'user_claimed': '成员认领'`。
- `kAuditDetailKeyLabels` 增加 `'created_by': '创建人'`、`'old_created_by': '原创建人'`、`'new_created_by': '新创建人'`、`'old_created_by_name': '原创建人姓名'`、`'new_created_by_name': '新创建人姓名'`。

---

## 5. 改动文件清单与预估规模

| 端 | 文件路径 | 动作 | 预估行数 |
|---|---|---|---|
| API | `material-storage/api/app/settings.py` | 增 `claimable_creator_usernames`（默认 `"evan"`） | +6 |
| API | `material-storage/api/app/services/user_module_access.py` | 增 `resolve_claimable_creator_ids`、`ClaimDecision`、`evaluate_claim_status` | +85 |
| API | `material-storage/api/app/models/__init__.py` | `DirectoryUserOut` +`created_by`、`UserUpdateIn` +`created_by`、新增 `ClaimableUserItem`/`ClaimableUsersOut` | +35 |
| API | `material-storage/api/app/routers/directory.py` | 增 `GET /users/claimable`（置于 `/users/{user_id}` 前）、`POST /users/{user_id}/claim`、扩展 `PATCH /users/{user_id}` 及出参 `created_by` | +160 |
| API | `material-storage/api/app/routers/admin.py` | `_AUDIT_USER_KEYS` 增 `old_created_by`、`new_created_by` | +3 |
| API | `material-storage/api/tests/test_member_claim.py` | 新建后端集成测试套件（覆盖 §6 全部场景） | ~350 |
| Web | `material-storage/web/src/api/types.ts` | 增 `created_by` 与 `ClaimableUserItem`/`ClaimableUsersOut` | +20 |
| Web | `material-storage/web/src/api/hooks.ts` | 增 `useClaimMember`、认领搜索调用函数 | +25 |
| Web | `material-storage/web/src/components/ClaimMemberModal.tsx` | **新建** 认领成员弹窗组件 | ~190 |
| Web | `material-storage/web/src/components/UserPicker.tsx` | `debounceTimer` 从模块级改 `useRef`（防多实例冲突） | +6 |
| Web | `material-storage/web/src/pages/AdminUsersPage.tsx` | `UsersHeader` 增「认领成员」按钮；`EditUserModal` 管理员增「创建人」字段 | +45 |
| Web | `material-storage/web/src/lib/labels.ts` | `EVENT_TYPE_LABEL` 增 `user_claimed` + 计数注释同步 | +5 |
| Web | `material-storage/web/src/pages/AdminAuditPage.tsx` | 事件类型 Select 补中英文双匹配 `filterOption` + `v ?? ''`；`EVENT_TYPES` / `DETAIL_KEY_LABEL` 同步 | +25 |
| App | `material-storage/app/lib/models/admin_directory.dart` | `DirectoryUser*` +`createdBy`；新增 `ClaimStatus`/`ClaimableUser`/`ClaimableUsersResult` | +55 |
| App | `material-storage/app/lib/core/api/directory_api.dart` | 增 `searchClaimableUsers`、`claimUser`；`updateUser` 增 `createdBy` | +35 |
| App | `material-storage/app/lib/features/admin/claim_member_sheet.dart` | **新建** 认领成员弹层组件 | ~230 |
| App | `material-storage/app/lib/features/admin/admin_users_page.dart` | `PageHeader.actions` 增「认领成员」按钮 | +15 |
| App | `material-storage/app/lib/features/admin/user_edit_sheet.dart` | 管理员编辑态增 `UserPickerField` 创建人字段与差异提交 | +35 |
| App | `material-storage/app/lib/features/admin/audit_labels.dart` | 同步 `user_claimed` 与 `DETAIL_KEY_LABEL` | +12 |
| App | `material-storage/app/test/features/member_claim_test.dart` | **新建** Flutter widget 测试 | ~280 |

> 代码规范检查：所有新增文件均控制在 250 行以内；既有文件仅最小增量修改。

---

## 6. 测试与验证方案

### 6.1 后端集成测试（`tests/test_member_claim.py`，容器内 `pytest`）

- **权限与守门**：
  - T1：无用户模块权限的普通用户调 `GET /users/claimable` 与 `POST /users/{id}/claim` 均返回 `403`。
  - T2：非管理员调用 `PATCH /users/{id}` 携带 `created_by` 字段（哪怕改回自己）返回 `403`。
- **认领搜索规则与优先级**：
  - T3：空关键词 / 纯空格查询返回 `422`；按登录名片段、姓名片段模糊搜索命中正确结果，不匹配 email。
  - T4：目标成员含任一非授权组 → `claim_status == "ineligible"`，且不回显 `created_by_name`；直调 `POST /claim` 返回 `403`。
  - T5：目标成员既含非授权组又被他人认领 → 规则 1 优先，仍返回 `ineligible`（不泄露他人创建人）。
  - T6：目标为系统管理员账号（即使未加入任何组）或操作者本人 → 返回 `ineligible`，直调 `POST /claim` 返回 `403`。
  - T7：目标成员在授权组内但创建人非 Evan → `claim_status == "already_claimed"`，正确返回 `created_by_name`；直调 `POST /claim` 返回 `409`。
  - T8：目标成员在授权组内且创建人为 Evan → `claim_status == "claimable"`；调 `POST /claim` 返回 `200`，`created_by` 变为当前组长；随后该组长 `GET /users` 可见该成员，且可成功 `POST /disable` / `POST /enable` / `PATCH`。
- **并发与审计**：
  - T9：两名被授权组长并发/先后认领同一成员，第一人 `200`，第二人 `409`（detail 含第一人姓名），数据库 `created_by` 为第一人。
  - T10：认领成功后 `GET /admin/audit?event_type=user_claimed` 可查到记录，`details` 完整且 `resolved_names` 包含 `user_id`/`old_created_by`/`new_created_by`。
- **管理员修改创建人**：
  - T11：管理员 `GET /users/{id}` 返回 `created_by` + `created_by_name`；`PATCH /users/{id}` 修改 `created_by` 成功，原创建人列表失去该用户、新创建人列表出现该用户，`user_updated` 审计 `changes.created_by` 包含新旧值。
  - T12：管理员 `PATCH /users/{id}` 传不存在的 `created_by` / 传目标本人 UUID / 传 `null` / 传已停用用户 → 全部返回 `422` 且不落库（原子性）。
  - T13：回归 `test_user_delegation.py`、`test_directory.py`、`test_directory_users_ext.py` 全绿。

### 6.2 PC 端验证（`pnpm lint` + `pnpm build` + 浏览器实测）

- 被授权组长视角：用户页见【认领成员】按钮；点击弹窗输入关键词点查询，验证三态（越权置灰「你无法认领该成员」、已认领置灰「该成员已被认领 + 创建人」、可认领点击弹二次确认）；认领后自动出现在用户列表并可执行停用；编辑弹窗中**不出现**「创建人」字段。
- 系统管理员视角：编辑弹窗回显「创建人」（含非前 20 条创建人正确显示姓名而非 UUID），修改保存后列表「创建人」列更新。
- 审计页验证：在「事件类型」下拉框输入中文「认领」「创建」「停用」，下拉即时过滤命中；输入英文 `user_claimed` 同样命中；点击清除图标恢复全部；展开 `user_claimed` 和 `user_updated` 事件行，详情键值全部中文化展示。

### 6.3 APP 端验证（`flutter analyze` + `flutter test` + dev 测试包真机/模拟器实测）

- Widget 单测（`test/features/member_claim_test.dart`）：
  - A1：被授权用户打开用户页可见认领入口；搜索三态卡片渲染正确（置灰不可点 + 文案匹配），可认领行点击弹二次确认并触发 `claimUser`。
  - A2：管理员编辑用户 sheet 展示「创建人」`UserPickerField` 且仅变更时携带 `created_by`；非管理员编辑 sheet 不渲染「创建人」。
  - A3：`auditEventLabel('user_claimed') == '成员认领'`，且 `kAuditEventTypes` 包含 `user_claimed`。

---

## 7. 决策记录（已定稿，2026-12-07）

| # | 决策项 | 最终结论 | 理由 / 落地口径 |
|---|---|---|---|
| **D1** | 无任何用户组的普通成员是否允许组长认领 | **禁止**（已确认） | 要求目标成员至少属于 1 个组且 `target_group_ids ⊆ access.allowed_group_ids`；无组账号归入 `ineligible`（「你无法认领该成员」），杜绝空集子集越权与误认领未归组账号。 |
| **D2** | 「创建人为 Evan」的判定口径及 `created_by IS NULL` 老账号 | **env 配置 `CLAIMABLE_CREATOR_USERNAMES=evan`；NULL 不开放**（已确认） | 按 `lower(User.username)` 集合匹配（兼容 `evan/Evan` 大小写共存对，不硬编码 UUID）；`created_by IS NULL` 归入 `ineligible`，如需归属由管理员通过编辑页手动指定创建人。 |
| **D3** | 已停用的 Evan 账号是否允许搜索展示与认领 | **允许**（已确认） | 认领搜索不过滤 `is_active`，结果行展示「启用/停用」徽标，停用账号可正常认领（只改 `created_by`，不改 `is_active`）。 |
| **D4** | 系统管理员进入用户页是否展示【认领成员】按钮 | **展示**（已确认） | 权限严格复用 `is_user_manager ?? is_system_admin`；管理员使用时规则 1 不限用户组，规则 2 仍校验非 Evan / 非本人，避免 Evan 自我重复认领。 |
| **D5** | 管理员编辑修改创建人时是否允许清空为 `null` 或选已停用用户 | **均不允许**（按默认定稿） | 新创建人须为存在的活跃用户且非目标本人；原值为 `null` 或已停用时，只要管理员未改该字段即不传 `created_by`，不阻断其他字段编辑。 |
| **D6** | 管理员编辑修改创建人的审计事件归属 | **记入 `user_updated.details.changes.created_by`**（已确认） | 不额外新增独立事件，与 `name`/`email`/`groups` 变更同构；认领成员操作独立写 `user_claimed`（中文「成员认领」）。 |
| **D7** | 命中规则 1（`ineligible`）的成员是否隐藏当前创建人 | **隐藏**（按默认定稿） | `ineligible` 时接口 `created_by_name=null`，前端仅显示「你无法认领该成员」，避免泄露越权账号归属。 |

---

## 8. 部署与回滚说明

- **无数据库迁移、无 OpenFGA 模型变更**：代码向后兼容，可零停机平滑发布。
- **部署顺序**（沿用 `CLAUDE.md` 约定）：
  1. 后端同步代码并重启 `ms-api`（若需覆盖默认 `CLAIMABLE_CREATOR_USERNAMES="evan"`，改 `.env` 后须 `docker compose up -d --force-recreate ms-api`）。
  2. PC 端 `pnpm build` 后单独同步 `static/web` 产物。
  3. APP 端验证通过后按正常渠道发版（旧版 App 在后端升级后完全兼容，仅忽略新增的 `created_by` 字段）。
- **回滚**：直接回滚代码即可，无需任何数据库 downgrade。
