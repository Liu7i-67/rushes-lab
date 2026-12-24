# 项目重复文件检测与一键清理实施方案

- 日期：2026-12-24
- 状态：待实施
- 涉及范围：`material-storage/poc/openfga/`、`material-storage/api/`、`material-storage/web/`

---

## 1. 背景与目标

### 1.1 需求背景
各项目中存在内容完全相同的重复素材文件，靠肉眼难以识别，既影响浏览与整理，也持续占用 HDD 原片存储空间。需要提供「一键检测指定项目重复文件 + 一键清理（仅保留最早一张）」能力。

### 1.2 目标清单
1. **精准判重**：基于 `size_bytes` 预过滤 + 文件内容 SHA-256 哈希（存入 `assets.content_hash` 缓存）识别指定项目内字节完全一致的活跃重复文件。
2. **保留策略与标签合并**：每组重复文件严格保留最早创建的一张（`created_at ASC, id ASC`）；清理前自动将待删重复文件的 `user_labels` 去重合并到保留文件上。
3. **物理删除**：清理动作直接物理删除重复资产（DB 行 + HDD MinIO 原对象 + SSD 缩略图/派生对象 + OpenFGA tuple + 审计日志）。
4. **权限集成到用户组**：新增组织级组开关 `duplicate_cleaner`，集成到「用户组管理」页面（`AdminGroupsPage.tsx`），与现有 `file_deleter` / `project_deleter` 模式完全一致。
5. **入口与体验**：在项目详情页工具栏（`ExplorerToolbar.tsx`）新增「重复文件」按钮，点击打开检测与清理弹窗，先预览统计与明细，再由用户确认执行清理。

### 1.3 非目标（本次不做）
- 不做视觉相似检测（pHash / dHash / 压缩图 / 不同分辨率同图）。
- 不做跨项目重复检测（仅限指定项目内）。
- 不在 `complete_upload` / 百度导入主链路中**同步**拉流算 SHA-256（避免大视频上传完成超时）；采用检测时按需懒计算并回写 `content_hash` 缓存。
- 不自动合并/覆盖 `notes` 备注（仅在预览弹窗中提示待删文件是否含备注）。
- 不改变既有单文件/批量软删与回收站两步制语义。

---

## 2. 现状调研与代码依据

### 2.1 数据表与哈希字段现状
- `material-storage/api/app/db/tables.py:158-206`：`Asset` 表目前**无内容哈希列**，仅有一列 `etag: Mapped[str | None] = mapped_column(String(128))`（第 168 行）。
  - `etag` **不可用于判重**：分片上传（multipart）的 ETag 是「各分片 MD5 再 MD5 + `-分片数`」，与单段上传或不同分片大小上传的同一文件不同。`material-storage/api/app/workers/baidu_backup.py:1993-1995` 已有明确说明。
  - `size_bytes: BigInteger`（第 172 行）已存在且可靠，可作为哈希计算前的高效预过滤键。
  - `user_labels: ARRAY(String(64))`（第 177-179 行）与 `notes: Text | None`（第 181 行）已存在。
  - `deleted_at: DateTime(timezone=True) | None`（第 186 行）标识软删状态。
  - `TimestampMixin` 提供 `created_at`。
- Alembic 最新迁移头：`material-storage/api/app/db/migrations/versions/2026_12_10_0027_folder_search_trgm_idx.py:21-22`（`revision = "20261210_0027"`, `down_revision = "20261204_0026"`）。
  - 注意历史顺序曾出现 `20261115_0021.py`，但链已收口到单头 `20261210_0027`（`2026_11_18_0021` 的 `down_revision` 指向 `20261115_0021`）。

### 2.2 存储与物理删除可复用基础设施
- `material-storage/api/app/services/presign.py:464-467`：`PresignService.get_object_streaming(bucket, key)` 返回 boto3 `StreamingBody`（支持 `iter_chunks()`）。
  - 内部为同步 boto3，**必须在 `asyncio.to_thread` 中执行并在 `finally` 中 `body.close()`**，避免阻塞事件循环或泄漏连接。
- `material-storage/api/app/services/asset_purge.py:106-163`：`purge_active_asset(...)` 已完整封装「活跃 asset 直接物理删除」：
  - 事务前快照 `bucket` / `key` / `filename` / `tags` / `project_id`；
  - `db.delete(asset)` + `db.commit()`；
  - `purge_object_verified(...)` 清理主存储 HDD 对象 + 缩略图 SSD 对象 + 主桶派生对象（如 `download_zip_key`），并 `head_object` 断言 `NoSuchKey`；
  - `cleanup_asset_tuples(...)` 清理 OpenFGA asset tuple；
  - 写入 `asset_purged` 审计（不带 `target_asset_id` 避免 FK violation，带 `target_project_id` 与 `target_minio_key`）。
  - 注意：其 `details["source"]` 默认为 `"baidu_backup_overwrite"`（第 150 行），调用时传入 `audit_details={"source": "duplicate_cleanup", "kept_asset_id": ..., "content_hash": ...}` 即可覆盖。

### 2.3 组织级用户组权限开关既有模式
本仓库已有成熟且高度一致的组级开关范式（`project_creator`、`project_deleter`、`folder_template_manager`、`artist_account_creator`、`file_deleter`、`stats_viewer`、`usage_stats_viewer`、`upload_stats_viewer`）：
1. OpenFGA 模型：`material-storage/poc/openfga/store.fga.yaml:60-100` 在 `type organization` 下定义 `define <relation>: [user, group#member]`。
2. `PermissionsService`：`material-storage/api/app/services/permissions.py:50-75` 的防御项元组登记 `("organization", "<relation>")`；第 679-695 行风格定义 `is_org_<relation>(self, *, user_id, organization_tenant_key)`。
3. 组织辅助函数：`material-storage/api/app/services/org.py:33-56` 定义 `user_is_org_<relation>(permissions, db, *, user_id)`（先 `get_default_organization(db)`，缺 org 返 `False`）。
4. `/me` 接口：`material-storage/api/app/routers/auth.py:165-260, 308-320` 在 `is_system_admin` 为 `False` 时用 `asyncio.gather` 并行查询各组织 flag，返回给前端做 UI 门控。
5. 用户组管理接口：`material-storage/api/app/routers/directory.py:1090-1165, 1280-1305, 1455-1545` 复用 `_read_flag_group_ids` / `_sync_group_org_flag`；PATCH 支持 tri-state `bool | None` 且审计记录 `{"old": old, "new": new}`。
6. 用户组管理前端：`material-storage/web/src/pages/AdminGroupsPage.tsx:337-455, 531-569` 使用 `SwitchRow` + `switchLabel` + tri-state `touched` 状态，列表展示徽标。

### 2.4 项目详情页工具栏与审计基线
- `material-storage/web/src/pages/ProjectDetailPage.tsx:1302-1340` 渲染 `ExplorerToolbar`（仅 PC ≥1024px 视图使用；compact 移动端另有分支）。
- `material-storage/web/src/components/ExplorerToolbar.tsx:24-100, 320-366` 是纯展示/受控组件（不调 API、不持业务状态），右区依次为：三视图切换、新建文件夹、上传、刷新、回收站、成员、删除项目。
- 审计文案与过滤基线：
  - `material-storage/web/src/lib/labels.ts:24-118`：`EVENT_TYPE_LABEL`（当前说明注释记录后端 71 种真实 event_type + 4 个历史死键 = 75 键）。
  - `material-storage/web/src/pages/AdminAuditPage.tsx:37-140`：`EVENT_TYPES` 数组与 `DETAIL_KEY_LABEL` 对象。

### 2.5 调用方与影响面排查
- `Asset` 表新增可空列 `content_hash`：所有现有 `INSERT` / `SELECT` / `AssetOut` 均无需改写即可兼容（NULL 安全）。
- `purge_active_asset` 当前仅被 `material-storage/api/app/workers/baidu_backup.py:1398, 1480` 调用；本次直接复用其既有签名，**不修改 `asset_purge.py` 内部契约**，对百度备份零影响。
- `/me`、`directory.py`、`AdminGroupsPage.tsx` 新增布尔字段均为可选/向后兼容增量，不破坏旧客户端（含移动端 App）。

---

## 3. 已确认的决策与前提假设

### 3.1 与用户确认的关键决策
| 决策项 | 结论 |
| --- | --- |
| 清理方式 | **物理删除**（直接调用 `purge_active_asset`，不经软删回收站） |
| 哈希存储 | **新增 `assets.content_hash` 列**（`VARCHAR(64)`, nullable, 建索引），缓存计算结果 |
| 前端入口 | **项目详情页工具栏**（`ExplorerToolbar.tsx` 右区） |
| 权限控制 | **集成到用户组配置界面**，新增组织级开关 `duplicate_cleaner`（`AdminGroupsPage.tsx`） |
| 标签合并 | **自动将待删文件的 `user_labels` 去重合并到保留的最早一张** |

### 3.2 方案成立的关键前提
- 无论当前用户停留在项目根目录还是某个子文件夹，工具栏按钮检测范围始终为**当前整个项目**（弹窗标题明确标注项目名称）。
- **敏感目录保护红线**（对齐现有 `delete_asset(hard=true)` 与标签盲搜策略）：
  - `is_system_admin` 可检测与清理整个项目（含 `is_sensitive = true` 的目录）；
  - 非系统管理员（即通过组级 `duplicate_cleaner` 开关获权者）必须**自动排除** `folder.is_sensitive = true` 的目录，既不暴露敏感目录重复数量，也不允许对敏感资产执行物理删除。
- 0 字节空文件（`size_bytes == 0`）默认不纳入重复检测，避免把占位空文件误当重复素材删除。

---

## 4. 总体设计方案

### 4.1 架构与数据流

```mermaid
flowchart TD
    A["用户点击项目详情页工具栏「重复文件」"] --> B["GET /projects/{id}/duplicates/scan"]
    B --> C{"权限校验: can_view(project) 且 (is_system_admin ∨ duplicate_cleaner)"}
    C -->|否| D["403 Forbidden"]
    C -->|是| E["SQL 阶段1: 活跃资产按 size_bytes 分组(size>0, count>=2; 非admin排除 sensitive)"]
    E --> F{"存在候选组?"}
    F -->|否| G["返回 empty groups + 统计 0"]
    F -->|是| H["阶段2: 对 content_hash IS NULL 的候选文件在线程池流式读 MinIO 算 SHA-256"]
    H --> I["逐批回写 assets.content_hash 并 commit"]
    I --> J["阶段3: 按 content_hash 聚合(count>=2), 组内按 created_at ASC, id ASC 排序"]
    J --> K["前端弹窗展示预览: 保留项[0] / 待删项[1..] / 合并后标签 / 备注提示"]
    K --> L["用户勾选确认清理"]
    L --> M["POST /projects/{id}/duplicates/clean"]
    M --> N["后端重校验: 归属/活跃/权限/sensitive/content_hash一致/keep最早"]
    N --> O["去重合并 user_labels 到 keep 并 commit"]
    O --> P["逐个调用 purge_active_asset 物理删除 remove_asset_ids"]
    P --> Q["写汇总审计 project_duplicates_cleaned, 返回成功/失败明细"]
```

### 4.2 为什么选择两阶段分层 + 懒计算缓存
- 若直接全量扫项目下所有文件计算哈希，在 HDD MinIO（ADR-0008）上会产生大量无意义磁盘 I/O。
- 先在 PostgreSQL 按 `size_bytes` 过滤掉所有唯一大小文件，通常可砍掉 85%–95% 的 MinIO 读取。
- 算完的 SHA-256 持久化在 `assets.content_hash`，同一项目二次检测几乎是纯 SQL 秒级返回。

---

## 5. 详细改动清单

### 5.1 OpenFGA 模型
- **文件（修改）**：`material-storage/poc/openfga/store.fga.yaml`
- **改动**：
  - 文件头注释清单新增第 12 条（说明 `duplicate_cleaner`）；
  - `type organization` 的 `relations` 下新增：
    ```yaml
    define duplicate_cleaner: [user, group#member]
    ```
- **部署注意**：修改后**必须**执行 `cd material-storage/api && bash scripts/openfga_write_model.sh` 并重启 `ms-api`、`ms-worker`。

### 5.2 数据库迁移与 ORM 模型
- **文件（新增）**：`material-storage/api/app/db/migrations/versions/2026_12_24_0028_asset_content_hash.py`
  - `revision = "20261224_0028"`
  - `down_revision = "20261210_0027"`
  - `upgrade()`：
    - `assets` 表新增可空列 `content_hash: VARCHAR(64)`（SHA-256 hex 固定 64 字符）；
    - 新增索引 `ix_asset_content_hash` on `assets(content_hash)`（也可部分索引 `WHERE content_hash IS NOT NULL` 节省空间；推荐普通 B-tree 保持与文件内其它迁移一致，或 `postgresql_where=sa.text("content_hash IS NOT NULL")`）。
  - `downgrade()`：先 drop index 再 drop column。
  - 兼容说明：纯增量可空列，旧代码无需 downgrade 即可正常运行。
- **文件（修改）**：`material-storage/api/app/db/tables.py`
  - `Asset` 类新增字段：
    ```python
    content_hash: Mapped[str | None] = mapped_column(String(64))
    ```
  - `__table_args__` 新增 `Index("ix_asset_content_hash", "content_hash")`。

### 5.3 权限服务与 `/me` 接口
- **文件（修改）**：`material-storage/api/app/services/permissions.py`
  - 在组织 relation 防御性补项元组中追加 `("organization", "duplicate_cleaner")`；
  - 新增方法：
    ```python
    async def is_org_duplicate_cleaner(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="duplicate_cleaner",
            object_type="organization",
            object_id=organization_tenant_key,
        )
    ```
- **文件（修改）**：`material-storage/api/app/services/org.py`
  - 新增 `user_is_org_duplicate_cleaner(permissions, db, *, user_id: str) -> bool`（完全复用 `user_is_org_file_deleter` 的 3 行模式）。
- **文件（修改）**：`material-storage/api/app/routers/auth.py`
  - `/me` 接口：
    - 初始化 `is_duplicate_cleaner = False`；
    - `is_system_admin` 时直通 `True`；
    - 非系统 admin 的 `asyncio.gather` 并行查询从 8 项扩展为 9 项，增加 `perms.is_org_duplicate_cleaner(...)`；
    - 返回 JSON 增加 `"is_duplicate_cleaner": is_duplicate_cleaner`。

### 5.4 用户组管理接口
- **文件（修改）**：`material-storage/api/app/routers/directory.py`
  - `DirectoryGroupOut` 新增 `can_clean_duplicates: bool = False`；
  - `GroupCreateIn` 新增 `can_clean_duplicates: bool = False`；
  - `GroupUpdateIn` 新增 `can_clean_duplicates: bool | None = None`（tri-state）；
  - `list_directory_groups`：增加 `dup_cleaner_ids = await _read_flag_group_ids(permissions, db, "duplicate_cleaner")`，回填 `can_clean_duplicates=g.id in dup_cleaner_ids`；
  - `create_directory_group`：若 `payload.can_clean_duplicates` 为 True，调用 `_sync_group_org_flag(..., relation="duplicate_cleaner", enable=True)` 并记入审计 `details`；
  - `update_directory_group`：按 `file_deleter` 完全同款写法做 tri-state 同步，若值变化则在 `details["can_clean_duplicates"] = {"old": dup_old, "new": payload.can_clean_duplicates}` 记审计。
  - 同步更新 `_read_flag_group_ids` / `_sync_group_org_flag` 的 docstring 列表。

### 5.5 重复检测与清理核心服务
- **文件（新增）**：`material-storage/api/app/services/duplicate_cleanup.py`
- **核心函数与职责**：
  1. `compute_stream_sha256(presign: PresignService, bucket: str, key: str, chunk_size: int = 1024 * 1024) -> str`
     - 同步函数（由调用方 `asyncio.to_thread` 调度）；
     - 调用 `body = presign.get_object_streaming(bucket, key)`；
     - 在 `try ... finally: body.close()` 中按 `body.iter_chunks(chunk_size)` 喂给 `hashlib.sha256()`，返回 `.hexdigest()`（64 位小写 hex）。
  2. `merge_user_labels(base_labels: list[str], extra_lists: list[list[str]]) -> list[str]`
     - 纯函数：保留 `base_labels` 原顺序，按顺序遍历 `extra_lists` 中每个标签（`strip()` 后非空且未出现过则追加，长度超 64 截断或跳过，避免违背 `ARRAY(String(64))` 约束）。
  3. `scan_project_duplicates(...) -> DuplicateScanResult`
     - 查该项目下未软删、非空（`size_bytes > 0`）的资产（非系统 admin 加 `Folder.is_sensitive.is_(False)`）；
     - **阶段 1（SQL 预过滤）**：按 `size_bytes` 分组筛出 `COUNT(*) >= 2` 的 `size_bytes` 集合；若为空直接返回空结果；
     - **阶段 2（按需哈希 + 缓存回写）**：查询匹配这些 `size_bytes` 的候选资产（同时 join `Folder` 取 `folder.name` / 完整路径名 / `is_sensitive`）；
       - 对 `content_hash IS NULL` 的资产，限制并发度（例如 `asyncio.Semaphore(4)`）调用 `asyncio.to_thread(compute_stream_sha256, ...)`；
       - 每算完一个（或每批 20 个）更新 `Asset.content_hash` 并 `db.commit()`，避免中途断开浪费已算结果；
       - 单资产读取失败（`ClientError` / 流异常）不中断整次扫描，记录到 `failed_assets: list[DuplicateFailedItem]`。
     - **阶段 3（分组排序）**：按 `content_hash` 分组，过滤出 `len(items) >= 2` 的组；每组内按 `(created_at, id)` 升序排列：
       - `keep = items[0]`
       - `remove = items[1:]`
       - 预计算 `merged_labels = merge_user_labels(keep.user_labels, [x.user_labels for x in remove])`
       - 计算 `reclaimable_bytes = sum(x.size_bytes for x in remove)`。
  4. `clean_project_duplicates(...) -> DuplicateCleanResult`
     - 入参：`project_id`、`groups: list[DuplicateCleanGroupIn]`（每组含 `keep_asset_id`、`remove_asset_ids`、`content_hash`）、`actor_user_id`、`is_system_admin` 等。
     - **逐组严格重校验**（后端不盲信前端快照）：
       - 一次性查出涉及的所有 `Asset` 与 `Folder`（`Folder.project_id == project_id`、`Asset.deleted_at.is_(None)`）；
       - 检查 `keep` 和每个 `remove` 均存在且属于本项目；非系统 admin 若任意项属于 `is_sensitive` 目录，跳过并记为 `skipped(reason="sensitive_forbidden")`；
       - 检查所有项 `content_hash` 非空且均等于入参 `content_hash`（不匹配则整组跳过并记 `hash_mismatch`）；
       - 确认 `keep` 确实是该组（`keep` + `remove`）中 `(created_at, id)` 最早的一张；若不是（并发/篡改），跳过并记 `keep_not_earliest`。
     - **执行顺序（每组）**：
       1. 若合并后 `user_labels` 与 `keep.user_labels` 不同，更新 `keep.user_labels = merged` 并 `await db.commit()`；
       2. 对 `remove_asset_ids` 逐个调用 `purge_active_asset(..., db=db, permissions=permissions, presign=presign, audit=audit, asset_id=rid, actor_user_id=actor_user_id, audit_details={"source": "duplicate_cleanup", "kept_asset_id": str(keep_id), "content_hash": group_hash})`；
       3. 捕获 `PurgeIncompleteError` 或其他异常，写入 `failed[]`，继续处理后续文件（避免单文件失败拖垮整批）；
       4. 统计 `deleted_count`、`reclaimed_bytes`、`merged_labels_count`、`skipped[]`、`failed[]`。
     - **汇总审计**：写一条 `event_type="project_duplicates_cleaned"`（含 `project_id`, `group_count`, `deleted_count`, `reclaimed_bytes`, `failed_count`, `skipped_count`）。

### 5.6 API 路由（挂载在 `projects.py`）
- **文件（修改）**：`material-storage/api/app/routers/projects.py`
- **新增 2 个端点**：
  1. `POST /api/v1/projects/{project_id}/duplicates/scan`（用 `POST` 而非 `GET`，因为会懒计算并回写 `assets.content_hash` 产生副作用，语义更严谨）
     - 守门：`project` 存在且未删 → 校验 `can_view`（系统 admin 直通）→ 校验 `is_system_admin or await user_is_org_duplicate_cleaner(permissions, db, user_id=str(user.id))`（否则 403）。
     - 返回 `DuplicateScanOut`：
       ```python
       class DuplicateAssetItem(BaseModel):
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
           content_hash: str
           size_bytes: int
           keep: DuplicateAssetItem
           remove: list[DuplicateAssetItem]
           merged_labels: list[str]
           reclaimable_bytes: int

       class DuplicateScanOut(BaseModel):
           project_id: uuid.UUID
           total_active_files: int
           candidate_files: int
           hashed_now_count: int
           duplicate_group_count: int
           duplicate_file_count: int
           reclaimable_bytes: int
           groups: list[DuplicateGroupOut]
           failed_assets: list[dict[str, str]]
       ```
  2. `POST /api/v1/projects/{project_id}/duplicates/clean`
     - 守门同上。
     - 入参 `DuplicateCleanIn`：`groups: list[DuplicateCleanGroupIn]`（每组限 `remove_asset_ids` 非空；总待删数加防御上限，如单次最多 500 个，防止单请求超长超时）。
     - 返回 `DuplicateCleanOut`：`deleted_count`, `reclaimed_bytes`, `merged_group_count`, `skipped`, `failed`。
- **并发防重（轻量 Redis 锁）**：在 `scan` / `clean` 执行前可加一个项目级 short TTL Redis lock（如 `ms:dup_lock:{project_id}`，`SET NX EX 300`），避免同一项目多人同时触发双份 HDD 哈希计算或清理竞态；拿不到锁返回 `409 Conflict("该项目正在执行重复文件检测或清理，请稍候")`，`finally` 中释放。

### 5.7 前端类型、Hooks 与审计文案
- **文件（修改）**：`material-storage/web/src/api/types.ts`
  - `Me` 接口新增 `is_duplicate_cleaner?: boolean;`
  - `DirectoryGroup`（及 Create/Update payload）新增 `can_clean_duplicates?: boolean;`
  - 新增 `DuplicateAssetItem`、`DuplicateGroupOut`、`DuplicateScanOut`、`DuplicateCleanIn`、`DuplicateCleanOut` 类型。
- **文件（修改）**：`material-storage/web/src/api/hooks.ts`
  - 新增 `useScanProjectDuplicates(projectId)` 与 `useCleanProjectDuplicates(projectId)`（清理成功后 `invalidateQueries` 刷新 `['assets']` 与 `['folders']`）。
- **文件（修改）**：`material-storage/web/src/lib/labels.ts`
  - `EVENT_TYPE_LABEL` 新增：`project_duplicates_cleaned: '项目重复文件清理',`
- **文件（修改）**：`material-storage/web/src/pages/AdminAuditPage.tsx`
  - `EVENT_TYPES` 数组同步追加 `'project_duplicates_cleaned'`；
  - `DETAIL_KEY_LABEL` 补充新键（`group_count`, `deleted_count`, `reclaimed_bytes`, `failed_count`, `skipped_count`, `kept_asset_id`, `content_hash`）。

### 5.8 前端用户组管理页
- **文件（修改）**：`material-storage/web/src/pages/AdminGroupsPage.tsx`
  - 参照 `can_delete_files` 的完整模式：
    - 新增 `dupCleanerTouched` tri-state 标记；
    - 建组态与编辑态均展示 `SwitchRow`：「允许组成员检测与清理重复文件」，问号 Tooltip 注明「授予后可在项目详情页工具栏执行重复文件检测与物理删除（不含敏感目录；系统管理员始终拥有权限）」；
    - 列表徽标：若 `group.can_clean_duplicates` 为 true，渲染 danger/crimson 小徽标「可清重」。

### 5.9 前端项目详情页工具栏与弹窗
- **文件（新增）**：`material-storage/web/src/components/ProjectDuplicatesModal.tsx`
  - 受控弹窗：`open`, `projectId`, `projectName`, `onClose`, `onCleaned`；
  - 打开时默认不自动发起扫描？**推荐打开后立即显示说明 + 「开始检测」按钮（或直接自动发起一次检测并在 loading 时展示「正在计算文件哈希，大项目可能需要数十秒…」）**，两种都合理；推荐自动发起检测 + 支持「重新检测」按钮，体验最顺滑。
  - **结果展示区**：
    - 顶部统计条：共检测到 X 组重复、Y 个可清理文件、预计释放 Z 空间；若 `failed_assets.length > 0` 显示黄色 Alert 列出跳过的文件。
    - 分组列表：默认全选所有重复组，允许用户取消勾选某个组（防止个别刻意归档的重复文件被误删）。
      - 绿色标签「保留（最早）」：文件名、所在目录路径、上传时间、现有标签；若待删项中有新标签，展示合并后的标签预览。
      - 红色标签「待清理（物理删除）」：逐行列出重复文件；若某待删文件含 `notes` 备注，显式标注黄色 Badge「含备注（不会自动合并）」。
  - **底部操作**：
    - 「一键清理所选（Y 个文件）」按钮（danger）；点击后弹出二次 `Popconfirm` 或确认提示：「将永久物理删除 Y 个重复文件（不可恢复，不进回收站），并自动将标签合并到保留文件，确认继续？」。
    - 清理完成后展示结果摘要（成功删除数、释放空间、失败/跳过数），并调用 `onCleaned()` 刷新当前目录文件列表与文件夹计数徽标。
- **文件（修改）**：`material-storage/web/src/components/ExplorerToolbar.tsx`
  - `ExplorerToolbarProps` 新增可选 props：`canCleanDuplicates?: boolean; onOpenDuplicates?: () => void;`
  - 在右区（刷新 / 回收站附近）渲染按钮：`{canCleanDuplicates && onOpenDuplicates && (<Tooltip title="按文件内容哈希检测整个项目的重复文件"><Button size="small" icon={<CopyCheck size={13} strokeWidth={2} />} onClick={onOpenDuplicates}>重复文件</Button></Tooltip>)}`。
- **文件（修改）**：`material-storage/web/src/pages/ProjectDetailPage.tsx`
  - 计算 `const canCleanDuplicates = !!me && (me.is_duplicate_cleaner ?? me.is_system_admin);`
  - 新增 `const [duplicatesOpen, setDuplicatesOpen] = useState(false);`
  - 向 `ExplorerToolbar` 传 `canCleanDuplicates` 与 `onOpenDuplicates={() => setDuplicatesOpen(true)}`；
  - 挂载 `<ProjectDuplicatesModal ... onCleaned={() => { void refetchFolders(); refetch(); }} />`。

---

## 6. 边界条件、异常处理与防新 Bug 设计

| 检查维度 | 风险与兜底设计 |
| --- | --- |
| **调用方全覆盖** | 复用既有 `purge_active_asset` 不改签名；`Asset.content_hash` 为可空增量列；`Me` / `DirectoryGroup` 新字段均为可选增量；`ExplorerToolbar` 新 props 可选，无其它调用方受影响。 |
| **状态与数据一致** | 清理接口后端重校验 `content_hash`、`project_id`、`deleted_at IS NULL`、`is_sensitive` 及 `(created_at, id)` 最早项；先 commit 合并后的 `user_labels` 再物理删重复文件，确保即便某张 `purge_active_asset` 失败也不会丢标签。 |
| **并发与幂等** | 项目级 Redis 锁（`ms:dup_lock:{project_id}`，`SET NX EX 300`）防止多人并发扫描或清理；单文件 `PurgeIncompleteError` 被捕获记入 `failed[]` 不阻断后续项；重复提交已删除 id 会优雅记入 `skipped[]`。 |
| **边界与异常输入** | 忽略 `size_bytes == 0` 的空文件；`user_labels` 合并时剔除空白并截断/过滤超 64 字符项；单次清理总数加防御上限（如 500）；`scan` 中单文件 MinIO 读取失败写入 `failed_assets` 不让整次扫描 500；无重复时返回清晰空态。 |
| **老数据与向后兼容** | 存量 `assets` 行 `content_hash` 初始均为 `NULL`，首次检测按 `size_bytes` 候选组按需补算并缓存，不强制全库一次性回填；旧代码与新 schema 完全兼容。 |
| **生命周期与资源** | `StreamingBody` 在 `finally` 中必须 `close()`；同步 boto3 一律放 `asyncio.to_thread`；前端弹窗关闭或切换项目时忽略过期请求回调 / 重置选中态。 |
| **存量路径防回归** | 不修改 `complete_upload`、不修改 `delete_asset` 两步制、不修改 `AdminGroupsPage` 已有开关状态机；`store.fga.yaml` 仅追加新 relation。 |

---

## 7. 实施注意事项与约束红线

> 以下约束面向直接接手执行的新对话，开工前必须逐条遵守：

1. **禁止触碰范围**：
   - 不改 `feishu-integration/`（已日落归档）。
   - 不改 `app/routers/assets.py` 的 `complete_upload` 主流程与 `delete_asset` 两步制逻辑。
   - 不改 `app/services/asset_purge.py` 的既有签名与行为（直接传 `audit_details` 覆盖 `source`）。
   - **禁止在开发机本地 docker 跑集成测试/验收**（见 `CLAUDE.md`：历史曾因 MinIO 测试桶吃满 181G E 盘）；常规验证走 shserver 验证机或 hh2 dev。
2. **OpenFGA 与迁移部署顺序不可反**：
   - Step A：先跑 `cd material-storage/api && bash scripts/openfga_write_model.sh`（推送新增的 `duplicate_cleaner` relation）；
   - Step B：跑 `alembic upgrade head`（应用 `20261224_0028`）；
   - Step C：重启 `ms-api`、`ms-worker`；
   - Step D：执行 `pnpm build`（产物输出到 `../api/app/static/web/`）并按环境要求同步 SPA。
   - 若未 push OpenFGA model 就启用新代码，`/me` 与组管理读写 `duplicate_cleaner` 会失败或静默回落 `false`。
3. **易错点提醒**：
   - `material-storage/api/app/services/permissions.py` 中的组织 relation 防御项常量漏加会导致不变量破损。
   - `AdminAuditPage.tsx` 的 `EVENT_TYPES` 与 `web/src/lib/labels.ts` 的 `EVENT_TYPE_LABEL` **必须两处同步**增加 `project_duplicates_cleaned`。
   - `material-storage/api/app/routers/auth.py` 的 `/me` 已有 `asyncio.gather` 并行查 flag，新增时注意元组解包数量（8 → 9）不要错位。
   - `ProjectDuplicatesModal.tsx` 属于**不可恢复物理删除**操作，二次确认文案必须明确写出「永久物理删除、不进回收站」。
   - Git 提交前确认仓库级邮箱为 `Evan <kevinfitzroy715@gmail.com>`，且不直推 `main`。
   - 完成后按 `AGENTS.md` 约定在 `scripts/changelog.md` 当天日期下追加变更条目。
4. **用户明确补充的口径（不可遗漏）**：
   - 清理方式是**物理删除**（非软删）；
   - 新增 `assets.content_hash` 缓存哈希；
   - 入口在**项目详情页工具栏**；
   - 权限开关集成在**用户组配置界面**；
   - **自动去重合并 `user_labels` 到保留的最早一张**。

---

## 8. 分步实施计划

- **Step 1：OpenFGA 模型与数据库迁移**
  - 修改 `store.fga.yaml` 新增 `duplicate_cleaner`；
  - 新增迁移 `2026_12_24_0028_asset_content_hash.py` 并在 `tables.py` 补 `Asset.content_hash` 与索引。
  - 自检：`alembic heads` 为单头 `20261224_0028`。
- **Step 2：组织级组开关后端链路**
  - 修改 `permissions.py`、`org.py`、`auth.py`（`/me` 并发 8→9）、`directory.py`（组 CRUD + tri-state 审计）。
  - 自检：`ruff check .` 与 `mypy app` 通过。
- **Step 3：重复检测与清理核心服务 + 路由**
  - 新增 `services/duplicate_cleanup.py`（含纯函数 `merge_user_labels`、流式 SHA-256、`scan_project_duplicates`、`clean_project_duplicates`）；
  - 修改 `routers/projects.py` 挂载 `/duplicates/scan` 与 `/duplicates/clean` 并接入 Redis 项目级防并发锁。
  - 自检：补充纯函数单测，验证 `ruff` 与 `mypy`。
- **Step 4：前端类型、Hooks、审计文案、用户组开关**
  - 修改 `types.ts`、`hooks.ts`、`labels.ts`、`AdminAuditPage.tsx`、`AdminGroupsPage.tsx`。
  - 自检：类型检查通过，无未同步的枚举键。
- **Step 5：项目详情页工具栏与重复文件弹窗**
  - 新增 `ProjectDuplicatesModal.tsx`；
  - 修改 `ExplorerToolbar.tsx`、`ProjectDetailPage.tsx`。
  - 自检：`pnpm lint` 与 `pnpm build` 通过。

---

## 9. 测试与验收方案

### 9.1 新增功能测试
1. **单测（`merge_user_labels`）**：去重保序、空串过滤、超 64 字符防御处理、保留项与待删项标签无交集/有交集。
2. **检测正常路径**：
   - 同项目不同目录下上传同一张图片 3 份（分别走单传与分片上传，使 `etag` 不同）：能正确归为 1 组，最早上传者为 `keep`，其余 2 份为 `remove`；
   - 二次检测时 `hashed_now_count == 0`（完全命中 `assets.content_hash` 缓存）。
3. **清理正常路径**：
   - 给第 2、3 份打不同 `user_labels`，清理后第 1 份标签包含去重后的全部标签；
   - 第 2、3 份 DB 行已删、MinIO 原对象与缩略图已删、审计出现 `asset_purged`（`source="duplicate_cleanup"`）及 `project_duplicates_cleaned`。
4. **权限与敏感目录**：
   - 普通用户未开组开关：工具栏不显示按钮，直调 API 返回 `403`；
   - 在 `AdminGroupsPage` 开启「允许组成员检测与清理重复文件」后刷新生效，按钮出现且可调用；
   - 非系统管理员检测含 `is_sensitive = true` 目录的项目：敏感目录里的重复文件不出现在结果中，即使伪造敏感 `asset_id` 调 `clean` 也被拒绝/跳过；
   - 系统管理员可检测和清理整个项目。
5. **边界与异常**：
   - 0 字节文件不被列入重复组；
   - `content_hash` 不匹配的伪造请求被后端拦截跳过；
   - 待删文件含 `notes` 时预览列表有醒目提示；
   - 同项目并发点击检测/清理时后者收到 `409`。

### 9.2 存量回归检查
- 用户组管理页面其它 8 个开关读写、审计记录不受影响；
- 项目详情页 `ExplorerToolbar` 现有按钮（新建文件夹/上传/刷新/回收站/成员/删除项目/批量条）行为正常；
- 普通文件上传、软删、回收站恢复、百度备份覆盖导入均无回归。

### 9.3 自动化校验命令
```bash
# 后端（在 material-storage/api/）
uv run ruff check .
uv run mypy app

# 前端（在 material-storage/web/）
pnpm lint
pnpm build
```
（容器内集成测试仅在 shserver / hh2 dev 执行，遵守 `CLAUDE.md`。）

---

## 10. 风险评估与回滚方案

### 10.1 主要风险与缓解
- **误删风险（物理删除不可恢复）**：前端默认展示每组明细（路径、时间、备注提示）并支持取消勾选个别组，二次确认明确提示不可恢复；后端重校验哈希与最早项。
- **首次扫描大项目 HDD I/O 较高**：通过 `size_bytes` 预过滤 + `Semaphore(4)` 限流 + 项目级 Redis 锁 + 逐批缓存回写 `content_hash` 缓解。
- **OpenFGA model 未推送导致 403/报错**：部署清单中把 `openfga_write_model.sh` 明确列为第一步。

### 10.2 回滚步骤
1. 回滚应用代码（API + SPA 产物）并重启 `ms-api`、`ms-worker`；
2. 数据库列 `assets.content_hash` 为可空增量，**回滚代码无需执行 `alembic downgrade`**（如需彻底移除，再执行 `alembic downgrade 20261210_0027`）；
3. OpenFGA `duplicate_cleaner` 为纯新增 relation，回滚旧代码无需移除（旧代码不查询它）。
