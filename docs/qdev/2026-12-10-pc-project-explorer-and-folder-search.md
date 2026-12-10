# PC 端项目详情页网盘化交互重构 & 全局文件夹搜索实施方案

- 日期：2026-12-10
- 状态：已实施（qdev 闭环,feat/pc-project-explorer 分支;专职测试 P0=0/P1=0,遗留 P2×8 记档见 changelog 2026-12-10）
- 涉及范围：`material-storage/web/`（PC 端项目详情页、全局搜索页、⌘K 命令面板、共享组件）、`material-storage/api/`（文件夹搜索接口、文件夹/混合多选打包 ZIP 接口与 worker、数据库索引迁移）

---

## 1. 背景与目标

### 1.1 需求背景与现存痛点

当前 PC 端【项目】详情页（`material-storage/web/src/pages/ProjectDetailPage.tsx`）采用「左目录树（260px）+ 中文件列表 + 右属性栏（320px）」三栏布局，存在以下明显体验问题：

1. **深层目录不可读**：左侧 `FolderTree` 宽度固定 260px，每深入一层缩进一次，目录层级较多时后代文件夹名称被严重挤压截断，根本无法辨认。
2. **主内容视野受限**：左右两栏共占去 580px 宽度，在 1280px–1440px 常见桌面视口下，文件列表与瀑布流（尤其是 5 列小图）可用空间不足。
3. **交互不符合桌面文件管理器 / 百度网盘直觉**：缺少层级面包屑与项目根目录视图；文件夹和文件操作分散在树节点 `...`、顶部 header、actions bar、表格行尾按钮、右栏面板五处；不支持双击直接预览文件；无法将整个文件夹连同内部子目录打包为 ZIP 下载。
4. **全局搜索盲区**：PC 端全局搜索（`/search` 与顶栏 `⌘K`）当前只查 `GET /api/v1/assets/search`（命中文件名、标签、备注），**搜不到文件夹名称**，也无法直接定位跳转到项目内对应文件夹层级。

### 1.2 核心目标（可验收）

1. **纯单栏网盘式项目详情页（仅 PC `>=1024px`）**：移除左侧目录树与常驻右侧属性栏，主内容区全宽展示当前层级的「直接子文件夹（置顶）+ 文件」；访问 `/projects/:projectId` 展示项目根目录（一级文件夹列表），双击文件夹进入 `/projects/:projectId/folders/:folderId`。
2. **顶部动态路径面包屑**：展示 `项目名 / 祖先目录... / 当前目录`，支持点击任意层级跳转（带浏览器前进/后退历史），层级过深时自动将中间路径折叠为可点击下拉菜单，确保当前目录与父目录名称始终清晰完整。
3. **统一网盘交互手势**：全视图统一「单击勾选/取消勾选、双击文件夹进入、双击文件直接打开 `AssetPreviewModal` 预览、右键目标/空白处弹出上下文悬浮菜单」。
4. **顶部工具栏与右键菜单合理分工**：顶部保留容器级按钮（新建文件夹、上传、刷新、回收站、成员、删除项目、三视图切换）及勾选后动态展示的批量操作条；所有单体及选中项操作均支持在目标上右键触发；属性/打标/备注/文件夹权限通过右键菜单滑出右侧 `Drawer` 查看与编辑。
5. **保留三视图切换**：完整保留【详情】【小图】【大图】三种展示模式（持久化 `localStorage`），三种视图均支持子文件夹与文件共存展示及统一勾选/双击/右键交互。
6. **整夹与混合多选打包 ZIP 下载**：支持对单个文件夹右键打包下载，以及多选「多个文件夹 / 文件夹+文件混合」一并打包为一个 ZIP 下载；ZIP 内保留完整相对目录层级与空子目录；复用后端现有异步 arq worker + MinIO 6 小时缓存 + Chromium FSA 流式落盘体系，上限默认 `1000 文件 / 10 GiB`（`Settings` 可配置）。
7. **PC 全局搜索支持搜文件夹 + 统一跳转**：新增 `GET /api/v1/folders/search`（带完整路径面包屑与零泄露权限边界），`/search` 页面与顶栏 `⌘K` 命令面板同步展示匹配文件夹，点击直达 `/projects/:projectId/folders/:folderId`；PC 端文件搜索结果的「在文件夹中查看」统一跳新版项目详情页并自动翻页高亮定位；顺带修复存量搜索未过滤已逻辑删除项目（`Project.deleted_at`）的问题。

### 1.3 非目标（明确本次不做）

- **不改动移动端 Web（`compact <1024px`）布局与交互**：`ProjectDetailPage` 的 compact 分支保持现状，避免移动端回归。
- **不改动 Flutter 移动端 App（`material-storage/app/`）与 `ms-mcp`（`material-storage/mcp/`）**：后端既有 `GET /api/v1/assets/search`、`GET /api/v1/folders`、`POST /api/v1/assets/batch-download-link` 契约严格保持向后兼容。
- **不删除独立页 `FolderDetailPage`（`/folders/:folderId`）**：继续承接移动端搜索跳入及历史分享/书签直链。
- **本期不做主列表内的拖拽移动文件夹/文件（Drag & Drop）**：移动操作统一通过右键「移动到」复用现有 `MoveFolderModal` / `BatchMoveAssetsModal` 完成（留作后续可选增强）。
- **本期不做单文件任意改名（无后端接口）**：文件批量改名沿用现有 `BatchPrefixModal`（增删前缀），不新增单文件 rename 后端契约。
- **本期不改变 OpenFGA 授权模型（`store.fga.yaml`）及审计事件枚举数**：沿用既有 `signed_url_issued` / `download_denied` 事件与 v4 权限关系，不触发 OpenFGA model 重推与审计计数基线变动。

---

## 2. 现状调研与代码依据

### 2.1 前端现状与可复用基础设施

| 维度 | 代码事实与依据 |
| --- | --- |
| 技术栈与样式 | React 19 + Ant Design 6.4.2 + `lucide-react` + React Router 7 + TanStack Query 5 + Axios（`material-storage/web/package.json:12-48`）。**无 Tailwind**，使用 CSS 变量 `src/styles/tokens.css`（`--ms-*`）+ 内联 `React.CSSProperties`。TypeScript 开启 `verbatimModuleSyntax`、`erasableSyntaxOnly`、`noUnusedLocals/Parameters`（`tsconfig.app.json:13-22`）。 |
| PC / 移动双态机制 | 单一断点 hook `useCompactViewport()`（`<1024px`，`src/lib/use-viewports.ts:11-14`）。**铁律**：所有 hooks 必须在组件顶层无条件调用，分支只切 JSX（`use-viewports.ts:7-9`）。 |
| 路由与项目详情页 | `/projects/:projectId` 与 `/projects/:projectId/folders/:folderId` 均指向 `ProjectDetailPage`（`src/App.tsx:84-85`）。现实现会在 `paramFolderId` 为空时通过 `useEffect` 自动选中 `folders[0]`（`src/pages/ProjectDetailPage.tsx:88-99`），且桌面分支（`:1157-1500`）未渲染面包屑。 |
| 现有面包屑 | `src/components/AppBreadcrumb.tsx:1-34` 仅对 `/projects/*` 显示 `项目 / <项目名>`，不含文件夹路径层级；同时被 `FolderDetailPage`、`SearchPage`、`/approvals` 复用。 |
| 三视图切换 | `src/hooks/use-view-mode.ts:12`（localStorage key `'ms-pc-folder-view-mode'`）+ `src/components/FolderViewModeSwitch.tsx:1-34`（AntD `Segmented`：`detail` / `small` / `large`）+ `src/components/AssetWaterfallList.tsx:1-141`（小图 5 列、大图 2 列，贪心最短列）+ `src/components/AssetWaterfallItem.tsx:1-169`。 |
| 右键菜单组件 | 项目当前未引入 Radix/Floating UI，且全库尚无 `onContextMenu` 用法。AntD `Dropdown` / `Menu` 与自定义 fixed 浮层可零新增依赖实现。 |
| 可直接复用的弹窗/抽屉 | `NewFolderModal`、`RenameFolderModal`、`MoveFolderModal`、`BatchMoveAssetsModal`、`BatchPrefixModal`、`FolderTrashModal`、`ProjectMembersDrawer`、`RequestAccessModal`、`RequestLinkCreateModal`、`ShareModal`（已支持 `kind: 'folder'` 且 `hooks.ts:745-755` 已有 `useShareFolder`，仅缺入口）、`AssetPreviewModal`（支持 `list`/`index`/`onIndexChange` 与 `←/→` 切张）、`AssetSummaryPanel`、`FolderInvitePanel`、`FolderGrantsPanel`。 |
| 现有单文件与批量下载 | `src/lib/asset-download.ts:129-228` + `src/lib/download-store.tsx:120-248`。桌面 Chromium 走两段式 FSA（`pickSaveTarget` 须在用户点击手势内立刻调用，随后 `postBatchDownloadLink` 每 3s 轮询，就绪后 `streamToHandle` 写入）；非 FSA（Firefox/Safari）重签 `as_attachment: true` 走直连下载。轮询上限 `bulkPollCapMs` 自适应 180s–900s。 |
| 现有全局搜索 | 两处入口：`src/components/AppHeader.tsx:332-527`（PC 顶栏 `⌘K` `CommandPalette`）和 `src/pages/SearchPage.tsx:44-284`（`/search?q=&focus=`），二者是 `useSearchAssets`（`src/api/hooks.ts:572-576`）在 Web 端的全部调用方。`SearchPage` 文件详情 Drawer 的「在文件夹中查看」当前跳 `/folders/${focused.folder_id}?asset=${focused.id}`（`SearchPage.tsx:262`）。 |
| 深链定位模式 | `src/pages/FolderDetailPage.tsx:44-151` 已完整实现 `?asset=<uuid>` 定位：`useLocateAsset` → render 期幂等跳页 → `consumedAsset` 一次性消费闸 → `highlightId` 高亮 + `[data-asset-id]` `scrollIntoView` + 自动开详情。 |

### 2.2 后端现状与约束依据

| 维度 | 代码事实与依据 |
| --- | --- |
| 数据表与索引 | `folders` 表（`app/db/tables.py:127-149`）采用邻接表（`parent_folder_id`），无 `ltree` / `deleted_at`（硬删空夹）；仅有 `uq_folder_project_prefix` 和 `ix_folder_project_sensitive`，**无 `parent_folder_id` 索引，也无 `folders.name` 的 `pg_trgm` GIN 索引**。`pg_trgm` 扩展已由 migration `0006` 创建。当前 Alembic 单头 revision 为 **`20261204_0026`**（`app/db/migrations/versions/2026_12_04_0026_push_device_tokens.py:33`）。 |
| 文件夹列表与计数 | `GET /api/v1/folders?project_id=...`（`app/routers/folders.py:519-610`）返回项目内全部可见文件夹扁平列表，用迭代 DFS 沿 `parent_folder_id` 回累 `direct_file_count` / `subtree_file_count`（不依赖 `minio_prefix`）。**注意**：单夹接口 `GET /api/v1/folders/{folder_id}`（`folders.py:613-694`）返回 `my_can_*` 与 `my_delete_grant`，不含文件计数。 |
| OpenFGA 权限模型与敏感夹历史暗坑 | 见 `material-storage/poc/openfga/store.fga.yaml:96-166`：<br>1. `folder` 继承父 `project`/`folder`，`explicit_*` 仅一级目录可用；`asset.can_download = explicit_downloader or can_download from parent`。<br>2. `sensitive_folder` 仅可挂 `project`（一级），`can_view`/`can_download` **不继承**自 project（含 project admin 也不自动可见，仅 `is_system_admin` 业务层直通）；`can_upload = can_download`。<br>3. **关键历史暗坑**（`folders.py:74-90, 586-601`）：`create_folder` 曾允许在敏感夹下建普通子夹，其 OpenFGA parent 写成 `folder:<sensitive_id>` 成为 FGA 孤儿（`Folder.is_sensitive=False` 会被 SQL 查出）。**文件夹搜索与整夹打包必须显式防范敏感夹后代孤儿泄露！** |
| 现有异步 ZIP 打包体系 | `POST /api/v1/assets/batch-download-link`（`app/routers/assets.py:1970-2434`）+ `app/workers/batch_download.py:1-700`：<br>- Python 标准库 `zipfile`（`ZIP_STORED` + `force_zip64=True` + 1MB 分块流式拷贝）+ 64MB multipart 上传 MinIO `derivatives/batch/{key}.zip`（`Metadata.kind = "batch_download_zip"`）。<br>- Redis 三段原子 Lua 锁闸（`batchzip:keygate:{key}` + `batchzip:active:{user_id}` TTL 2400s，每用户同时 1 个打包任务，跨 key 429）、失败标记 `batchzip:fail:{key}`（TTL 600s）、作业记录 `batchzip:job:{user}:{key}`（TTL 3600s）。<br>- Worker 单进程 `_PACK_SEMAPHORE = asyncio.Semaphore(2)`（`timeout=1800, max_tries=1`），阻塞 IO 全走 `_to_thread` + `_INFLIGHT` 60s 宽限收尾，60s 延迟清理临时目录。<br>- `cleanup_batch_zips` cron 每 10 分钟扫描全桶 `derivatives/batch/^[0-9a-f]{16}\.zip$`，超 6h 且 `Metadata.kind == "batch_download_zip"` 自动清理。<br>- `.livp` 就绪时解包为 `.jpg` + `.mp4` 写入，未就绪回落原始 `.livp`（折算体积 ×3）。 |
| 现有盲搜与存量缺陷 | `GET /api/v1/assets/search`（`app/routers/assets.py:907-999`）返回裸数组 `list[SearchResultOut]`；非系统 admin 通过 `list_objects(can_view)`（`folder` + `sensitive_folder`）并集 `public` 项目非敏感夹过滤。**存量缺陷**：未过滤 `Project.deleted_at.is_(None)`，已逻辑删除项目的素材仍会被搜出；此外已知未修问题 F9 为 OpenFGA `list_objects` 返回条数上限。 |
| 关联调用方排查 | - `GET /api/v1/assets/search`：被 Web（`AppHeader.tsx:351`、`SearchPage.tsx:59`）、Flutter App（`app/lib/core/api/assets_api.dart:128-139`）、`ms-mcp`（`mcp/src/ms_mcp/toolimpl.py:164-171, 408-416`）及 `tests/test_search_labels.py` 消费 → **不可破坏响应结构**。<br>- `POST /api/v1/assets/batch-download-link`：仅 Web `ProjectDetailPage.tsx:282` 与 2031 行单测 `tests/test_batch_download_link.py` 消费 → **保持原端点不动，新增独立打包端点复用底层设施**。<br>- `FolderTree.tsx`：被 compact `ProjectDetailPage` Drawer、`MoveFolderModal`、`BatchMoveAssetsModal`、`BaiduNewTaskModal` 复用 → **保留不删**。<br>- `AssetWaterfallList` / `AssetWaterfallItem`：同时被 `FolderDetailPage` 复用 → **新增回调 props 必须全部可选**。 |

---

## 3. 已确认的决策与前提假设

### 3.1 与用户确认的关键决策

| 编号 | 决策项 | 确认结论 |
| --- | --- | --- |
| D1 | PC 项目详情页整体布局 | **纯单栏百度网盘布局**（移除左侧目录树与常驻右侧属性栏）：主区域全宽展示「当前目录子文件夹 + 文件」，属性/打标/备注/文件夹权限通过右键菜单（及单选快捷入口）滑出右侧 `Drawer` 查看与编辑。 |
| D2 | 顶部工具栏与右键菜单分工 | 顶部保留容器级按钮（新建文件夹 / 上传 / 刷新 / 回收站 / 成员 / 删除项目 / 三视图切换）+ 勾选后动态展示批量操作条；所有单体与选中项操作均支持在目标上右键菜单触发，空白处右键可新建文件夹 / 上传 / 刷新 / 切视图。 |
| D3 | 整夹与多选打包 ZIP 范围及上限 | 支持**单文件夹右键打包** + **多选混合打包（多个文件夹 / 文件夹+文件一并打成一个 ZIP）**；复用现有异步 arq worker + MinIO 6h 缓存 + Chromium FSA 流式落盘，保留完整相对目录层级；默认上限 **1,000 文件 / 10 GiB**（通过 `Settings` 可配置）。 |
| D4 | PC 全局搜索改造范围与跳转 | `/search` 页面与顶栏 `⌘K` 命令面板均支持搜文件夹（展示所属项目与完整路径面包屑），点击直达 `/projects/:projectId/folders/:folderId`；PC 端文件搜索结果点击「在文件夹中查看」统一跳新版项目详情页（`/projects/:projectId/folders/:folderId?asset=:assetId`）并自动定位高亮。 |

### 3.2 前提假设

1. **项目根目录（Level-0）不直存文件**：数据库 `assets.folder_id` 为必填外键，项目根下只能存在一级文件夹，因此处于项目根目录时不可直接上传文件（顶栏「上传」按钮禁用并提示「请先进入文件夹再上传」）。
2. **Worker 单进程部署假设不变**：`_PACK_SEMAPHORE = asyncio.Semaphore(2)` 沿用现有单进程 `ms-worker` 约定（见 `batch_download.py:80-82`）。
3. **跨项目混合打包不存在**：前端勾选均在单个项目详情页内发生，后端仍做单桶/同项目断言防御。
4. **敏感目录不可新建子文件夹**：`sensitive_folder` 在 OpenFGA 中仅允许挂在 `project` 下一级；PC 新版前端在敏感目录内及右键敏感文件夹时禁用「新建子文件夹」，防止再产生历史 FGA 孤儿目录。

---

## 4. 总体设计方案

### 4.1 核心设计思路与关键取舍

1. **后端 ZIP 打包：新增统一归档端点 + 深度复用 Worker 基础设施**
   - **选型**：保持 `POST /api/v1/assets/batch-download-link` 原封不动，新增 `POST /api/v1/folders/archive-download-link`（支持 `folder_ids` + `asset_ids` 任意组合）及 worker job `generate_archive_download_zip`。
   - **理由**：避免破坏 `test_batch_download_link.py`（2031 行契约测试）中 `max_length=100` 和扁平 ZIP 结构契约；同时共享 `_PACK_SEMAPHORE`、Redis 原子锁闸（`batchzip:active:{user_id}` / `batchzip:keygate:{key}`）、MinIO `derivatives/batch/{16hex}.zip` 目录与 `Metadata.kind="batch_download_zip"` 守卫，使现有 `cleanup_batch_zips` cron **零改动自动清理归档包**。
   - **Manifest 外置 Redis**：由于归档包最多含 1,000 个带相对路径的条目，将解析后的打包清单写入 `batchzip:manifest:{key}`（TTL 3600s），arq 入队仅传 `(user_id, token, bucket, key)` 四个轻参数，避免队列消息膨胀。
   - **OpenFGA 分层校验优化**：利用 `store.fga.yaml:156-160`（`asset.can_download = explicit_downloader or can_download from parent`）的数学单调性，先对子树涉及的 distinct folders 批量检查 `can_download`——命中 `True` 的文件夹内全部活跃文件直接放行，仅对文件夹 `can_download=False` 的残留文件降级做单文件 `asset#can_download` 检查（并发度上限 20）。一个含 800 个文件、15 个子目录的文件夹仅需 15 次 OpenFGA 检查而非 800 次。

2. **后端文件夹搜索：新增独立端点 + 向上递归 CTE 拼路径**
   - **选型**：新增 `GET /api/v1/folders/search`（声明在 `GET /{folder_id}` 之前！），不动 `GET /api/v1/assets/search` 的返回结构（仅在 `assets/search` 补 `Project.deleted_at.is_(None)` 过滤）。
   - **路径回溯**：对命中文件夹（≤50 条）使用 PostgreSQL `WITH RECURSIVE` 向上追溯 `parent_folder_id`（加 `depth < 64` 止环守卫），复杂度为 O(命中数 × 层深)，不随项目总目录数膨胀；同时在路径构建时二次核验「非敏感目录的任何祖先不能是未授权敏感夹」，彻底封死历史孤儿侧信道。

3. **前端 PC 项目详情页：单栏模块化拆分，不继续膨胀 1621 行单文件**
   - `ProjectDetailPage.tsx` 已达 1621 行。本次将 PC 新版核心部件拆分为独立、低耦合的子组件：
     - `ProjectExplorerBreadcrumb.tsx`：路径面包屑（自动折叠中间层级 + 返回上一级 + 敏感/权限徽标）
     - `ExplorerToolbar.tsx`：顶部双态工具栏（容器级操作 + 勾选批量操作条 + 三视图切换）
     - `ExplorerContextMenu.tsx`：全局单实例受控右键悬浮菜单（文件夹单体 / 文件单体 / 多选批量 / 空白区四态 + 视口边缘防溢出）
     - `ExplorerFolderGrid.tsx`：小图/大图视图下的置顶文件夹卡片网格区
     - `ExplorerDetailTable.tsx`：详情视图下的「子文件夹 + 文件」统一表格
     - `FolderInspectorDrawer.tsx`：右侧滑出属性与权限抽屉（文件态复用 `AssetSummaryPanel`，文件夹态整合基本信息 + `FolderInvitePanel` / `FolderGrantsPanel` + `申请链接`）
     - `useArchiveDownload.ts`：统一打包下载编排 hook（两段式 FSA + 3s 轮询 + 重试 + 卸载取消 + 跳过提示）

### 4.2 核心架构与交互数据流

```mermaid
flowchart TD
    subgraph PC_UI["PC 端前端 (≥1024px)"]
        CMD["顶栏 ⌘K 命令面板"]
        SEARCH["/search 全局搜索页"]
        PROJ["ProjectDetailPage (纯单栏)"]
        BC["ProjectExplorerBreadcrumb\n项目 / 祖先... / 当前夹"]
        TB["ExplorerToolbar\n容器按钮 + 勾选批量条 + 三视图"]
        VIEW["主内容区\n详情表 / 小图网格+瀑布流 / 大图网格+瀑布流"]
        CTX["ExplorerContextMenu\n右键菜单 (夹/文件/批量/空白)"]
        DRAWER["FolderInspectorDrawer\n右侧滑出属性/标签/权限"]
        PREVIEW["AssetPreviewModal\n双击文件直开预览"]
        DLHOOK["useArchiveDownload\nFSA保存框 + 3s轮询 + 流式写盘"]
    end

    subgraph API["FastAPI 后端"]
        FSEARCH["GET /api/v1/folders/search\npg_trgm + FGA + 向上CTE"]
        ASEARCH["GET /api/v1/assets/search\n补 deleted_at 过滤"]
        ARCH_EP["POST /api/v1/folders/archive-download-link\n子树展开 + 分层FGA + 清单落Redis"]
    end

    subgraph INFRA["基础设施"]
        PG[("PostgreSQL\nfolders + ix_folder_name_trgm")]
        REDIS[("Redis\n锁闸 + job记录 + manifest")]
        WORKER["arq Worker\ngenerate_archive_download_zip\n共享 _PACK_SEMAPHORE(2)"]
        MINIO[("MinIO\nderivatives/batch/{16hex}.zip\n6h cron 自动清理")]
    end

    CMD & SEARCH --> FSEARCH & ASEARCH
    CMD & SEARCH -->|"点击文件夹 / PC文件定位"| PROJ
    PROJ --- BC & TB & VIEW & CTX & DRAWER & PREVIEW
    CTX & TB -->|"整夹 / 混合打包"| DLHOOK
    DLHOOK --> ARCH_EP
    FSEARCH --> PG
    ARCH_EP --> PG & REDIS
    ARCH_EP -->|"miss 入队"| WORKER
    WORKER -->|"读 manifest + 短会话查 Asset"| PG & REDIS
    WORKER -->|"流式写 ZIP(保留相对路径)"| MINIO
    ARCH_EP -->|"ready 签 presigned URL"| MINIO
```

### 4.3 打包下载状态流转时序

```mermaid
sequenceDiagram
    participant U as 用户 (PC浏览器)
    participant FE as useArchiveDownload
    participant API as POST /folders/archive-download-link
    participant R as Redis (锁/记录/Manifest)
    participant W as arq Worker
    participant S3 as MinIO (derivatives/batch/)

    U->>FE: 右键文件夹「下载」或勾选多项目点「打包下载」
    alt 支持 Chromium FSA
        FE->>U: 立刻 showSaveFilePicker(suggestedName) 获取 handle
    end
    FE->>API: 首次 POST {folder_ids, asset_ids, as_attachment}
    API->>API: BFS展开子树 + 敏感孤儿过滤 + 分层FGA + 上限校验(≤1000/≤10GiB)
    API->>R: 写 job_record + manifest(key)
    API->>S3: head derivatives/batch/{key}.zip
    alt 缓存命中且 < 6h
        API-->>FE: {status: "ready", url, filename, skipped...}
        FE->>S3: FSA streamToHandle / 直连下载
    else 缓存未命中
        API->>R: Lua 原子抢双锁 (keygate + user_active)
        API->>W: enqueue generate_archive_download_zip(user, token, bucket, key)
        API-->>FE: {status: "packing", key, ...}
        loop 每 3s 轮询 (带 resume_key, 自适应上限 180s-900s)
            FE->>API: POST {folder_ids, asset_ids, resume_key}
            W->>R: 读 manifest + 流式拉原片/解livp写带目录ZIP
            W->>S3: multipart upload (Metadata.kind=batch_download_zip)
            W->>R: 回写 livp_raw_count_actual + Lua 释放双锁
            API->>S3: head 命中 → 复检权限 → 签发剩余寿命 presigned URL
            API-->>FE: {status: "ready", url, ...}
        end
        FE->>S3: FSA streamToHandle(复用原 handle) / 直连下载
    end
```

---

## 5. 详细改动清单

### 5.1 数据库迁移与配置（Backend）

#### 1. `[新增]` `material-storage/api/app/db/migrations/versions/2026_12_10_0027_folder_search_trgm_idx.py`
- **改动目的**：为 `folders.name` 添加 `pg_trgm` GIN 索引以支撑全局模糊搜索，为 `folders.parent_folder_id` 添加 B-tree 索引加速子树展开与向上回溯。
- **迁移头关系**：`revision = "20261210_0027"`，`down_revision = "20261204_0026"`（与现行单头严格衔接）。
- **核心变更**：
  ```python
  def upgrade() -> None:
      op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
      op.create_index(
          "ix_folder_name_trgm", "folders", ["name"],
          postgresql_using="gin",
          postgresql_ops={"name": "gin_trgm_ops"},
      )
      op.create_index("ix_folder_parent_folder_id", "folders", ["parent_folder_id"])

  def downgrade() -> None:
      op.drop_index("ix_folder_parent_folder_id", table_name="folders")
      op.drop_index("ix_folder_name_trgm", table_name="folders")
  ```
- **向后兼容**：纯增量索引迁移，旧代码与新 schema 完全兼容，回滚代码无需 downgrade。

#### 2. `[修改]` `material-storage/api/app/db/tables.py`
- **改动位置**：`Folder.__table_args__`（`:146-149`）。
- **具体变更**：同步声明 `Index("ix_folder_parent_folder_id", "parent_folder_id")` 与 `Index("ix_folder_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"})`（对齐 `Asset.__table_args__` 写法）。

#### 3. `[修改]` `material-storage/api/app/settings.py`
- **改动目的**：将归档打包上限参数化，支持 `.env` 动态调整（改后需 `up -d --force-recreate ms-api`）。
- **新增字段**：
  ```python
  archive_download_max_files: int = Field(
      1000, ge=1, le=10000,
      description="整夹/混合打包 ZIP 单次最大文件数上限",
  )
  archive_download_max_bytes: int = Field(
      10 * 1024**3, ge=1024**2,
      description="整夹/混合打包 ZIP 单次最大折算体积上限(默认 10GiB,livp 按 3x 折算)",
  )
  ```

---

### 5.2 全局文件夹搜索接口（Backend）

#### 4. `[修改]` `material-storage/api/app/models/__init__.py`
- **新增 Schema**（置于 `FolderUpdateIn` 后，约 `:437`）：
  ```python
  class FolderSearchResultOut(BaseModel):
      model_config = ConfigDict(from_attributes=True)

      id: uuid.UUID
      project_id: uuid.UUID
      project_name: str
      parent_folder_id: uuid.UUID | None = None
      name: str
      is_sensitive: bool
      path_names: list[str]      # 从一级文件夹到自身的名称链，如 ["2026拍摄", "精修"]
      path_ids: list[uuid.UUID]  # 与 path_names 一一对应的 folder UUID
      direct_file_count: int = 0
      created_at: datetime
      updated_at: datetime
  ```

#### 5. `[修改]` `material-storage/api/app/routers/folders.py`
- **新增端点**：`GET /api/v1/folders/search`（**必须声明在 `@router.get("/{folder_id}")` `:613` 之前**，避免 `"search"` 被路由匹配为 UUID 导致 422）。
- **入参**：`q: str = Query(..., min_length=1, max_length=200)`、`limit: int = Query(50, ge=1, le=200)`、`offset: int = Query(0, ge=0)`。
- **核心逻辑**：
  1. `q = q.strip()`，空串返回 `400 "q 不能为空"`；转义 `%`、`_`、`\`（复用或抽出 `_escape_like`）。
  2. **权限集合构建**（与 `assets.py:944-966` 严格同口径）：
     - `is_system_admin=True`：不过滤 FGA，仅过滤 `Project.deleted_at.is_(None)`。
     - 普通用户：并行调用 `permissions.list_objects(user.subject, "can_view", "folder")` 与 `permissions.list_objects(user.subject, "can_view", "sensitive_folder")`（记录 `allowed_sensitive_set`），再并集 `Project.visibility == "public"` 且 `Project.deleted_at.is_(None)` 且 `Folder.is_sensitive.is_(False)` 的文件夹 ID；为空则直接 `return []`。
  3. **主查询**：
     ```sql
     SELECT Folder, Project.name
     FROM folders
     JOIN projects ON folders.project_id = projects.id
     WHERE projects.deleted_at IS NULL
       AND <folder_id IN allowed_ids>
       AND folders.name ILIKE :pattern ESCAPE '\'
     ORDER BY folders.updated_at DESC, folders.id DESC
     LIMIT :limit OFFSET :offset
     ```
     （注意若要过滤历史孤儿，可按 `limit` 取回后检查祖先链，确保不含未授权敏感夹祖先）。
  4. **向上递归 CTE 构造完整路径**（仅针对本次命中的 ≤200 个 `matched_ids`）：
     ```sql
     WITH RECURSIVE anc(id, parent_folder_id, name, is_sensitive, depth) AS (
         SELECT id, parent_folder_id, name, is_sensitive, 0
         FROM folders
         WHERE id = ANY(:matched_ids)
         UNION ALL
         SELECT f.id, f.parent_folder_id, f.name, f.is_sensitive, a.depth + 1
         FROM folders f
         JOIN anc a ON f.id = a.parent_folder_id
         WHERE a.depth < 64
     )
     SELECT DISTINCT id, parent_folder_id, name, is_sensitive FROM anc
     ```
     在 Python 中以 `anc_map` 对每个命中文件夹迭代向上回溯（`seen` 集合防环）生成正序 `path_names`、`path_ids`；**孤儿安全守门**：若 `not is_system_admin` 且回溯链上出现任一祖先 `is_sensitive=True` 但 `anc.id not in allowed_sensitive_set`，则丢弃该条结果（防止敏感夹下历史普通子夹在 public 项目中被泄露）。
  5. **直属活跃文件计数**：一条 `SELECT folder_id, COUNT(*) FROM assets WHERE folder_id IN :final_ids AND deleted_at IS NULL GROUP BY folder_id` 填充 `direct_file_count`。

#### 6. `[修改]` `material-storage/api/app/routers/assets.py`（存量小修）
- **改动位置**：`search_assets`（`:954-988`）。
- **具体变更**：在 `public_rows` 查询（`:957-960`）与主 `stmt`（`:976-984`）补充 `Project.deleted_at.is_(None)`，同时在 `order_by` 补充 `Asset.id.desc()` 稳定次序，防止已逻辑删除项目的文件混入搜索结果。响应结构 `list[SearchResultOut]` **零改动**。

---

### 5.3 整夹与混合多选打包 ZIP（Backend + Worker）

#### 7. `[修改]` `material-storage/api/app/workers/batch_download.py`
- **改动目的**：扩展支持「带相对目录结构的归档打包」同时保持现有 `generate_batch_download_zip` 与 `cleanup_batch_zips` 100% 兼容。
- **具体变更**：
  1. **新增 Redis 键与常量**：
     - `batch_manifest_key(key: str) -> str`：`f"batchzip:manifest:{key}"`（TTL `JOB_RECORD_TTL = 3600`）。
  2. **新增路径段清洗与确定性哈希函数**：
     - `sanitize_zip_segment(name: str, fallback: str) -> str`：复用 `_LIVP_DL_ILLEGAL_CHARS`（`[<>:"/\\|?*\x00-\x1f]` → `_`）、去除尾部点/空格、拦截 `.` / `..`、Windows 保留设备名（`CON/PRN/AUX/NUL/COM1-9/LPT1-9`）加 `_` 后缀、空串回落 `fallback`；并截断单段长度 ≤ 120 字符防止 Windows MAX_PATH 异常。
     - `compute_archive_key(entries: list[tuple[str, str]], empty_dirs: list[str], readiness: dict[str, bool]) -> str`：
       以 `"archive-v1|"` 前缀区分扁平批量包，输入 `sorted((aid, rel_dir))` + `sorted(set(empty_dirs))` + `sorted(readiness.items())`，取 `sha256(...)[:16]`（16 位纯 hex，天然匹配 `cleanup_batch_zips` 的 `^[0-9a-f]{16}\.zip$` 清理守卫）。
     - `_dedupe_entry_path(rel_dir: str, filename: str, used: set[str]) -> str`：在指定 `rel_dir` 下按 Windows 风格 `(1)` 去重（`rel_dir` 为空时直接放 ZIP 根，非空时为 `f"{rel_dir}/{deduped_name}"`）。注意 `.livp` 解包成员同样落在该文件的 `rel_dir` 目录下（而非扁平抛到 ZIP 根）。
  3. **新增空目录条目写入**：
     - `_write_zip_dir_entry(zf: zipfile.ZipFile, rel_dir: str, used_dirs: set[str]) -> None`：写入 `zipfile.ZipInfo(filename=f"{rel_dir.rstrip('/')}/", date_time=...)` + `external_attr = (0o40755 << 16) | 0x10`，`zf.writestr(zinfo, b"")`。
  4. **新增 worker 函数 `generate_archive_download_zip(ctx, user_id, job_token, bucket, key)`**：
     - 完整复用现有锁续期 `renew_batch_locks` → 共享 `_PACK_SEMAPHORE`（120s 超时快速失败）→ `_prune_stale_tmp` → 自管 `_JOB_TIME_BUDGET_S = 1740s` deadline。
     - 从 Redis 读取 `batch_manifest_key(key)` JSON：`{"entries": [{"asset_id": str, "rel_dir": str}], "empty_dirs": [str]}`；若 manifest 缺失则按 `_BatchZipFailure` 失败收尾（前端点重试时端点会重建 manifest）。
     - 逐条按短 DB 会话 `async with sm() as db: row = await db.get(Asset, UUID(aid))`（行删/软删跳过），调用支持 `rel_dir` 参数的 `_append_asset(..., rel_dir=rel_dir)` 写入 ZIP。
     - 先写入全部 `empty_dirs` 目录条目（仅当最终 `written > 0` 才上传，全被删导致 `written == 0` 仍抛 `_BatchZipFailure` 不产空包）。
     - 上传至 `derivatives/batch/{key}.zip`，`ExtraArgs={"ContentType": "application/zip", "Metadata": {"kind": BATCH_ZIP_KIND, "contained-sha256": contained}}`（**完全复用 `cleanup_batch_zips` 6 小时清理链路**）。
     - 成功后 `writeback_livp_raw_count` + `release_batch_locks` + `_deferred_cleanup(tmpdir)`；失败/取消时 `_await_inflight_grace` + `_finish_failure` + `_deferred_cleanup(tmpdir)`。

#### 8. `[修改]` `material-storage/api/app/workers/main.py`
- **改动位置**：`WorkerSettings.functions`（`:1197` 附近）。
- **具体变更**：注册 `func(generate_archive_download_zip, timeout=1800, max_tries=1)`（与 `generate_batch_download_zip` 同规格）。

#### 9. `[新增]` `material-storage/api/app/services/archive_download.py`（或置于独立模块供 router 调用）
- **改动目的**：封装归档打包的纯逻辑（子树展开、嵌套去重、敏感孤儿过滤、分层 OpenFGA 校验、相对路径构建），避免 `folders.py` / `assets.py` 进一步臃肿。
- **核心数据结构与算法**：
  1. **入参/出参 Schema**：
     ```python
     class ArchiveDownloadLinkIn(BaseModel):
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
         status: Literal["ready", "packing", "failed"]
         key: str
         url: str | None = None
         expires_in: int | None = None
         filename: str
         total_files: int = 0                          # 本次入包允许下载的文件总数
         skipped_no_permission_count: int = 0          # 无权限跳过的文件数（不回敏感文件名）
         skipped_no_permission: list[uuid.UUID] = Field(default_factory=list)  # 仅返回最多前 50 个 id 供前端对照提示
         skipped_missing_count: int = 0
         livp_raw_count: int = 0
         retry_after_seconds: int | None = None
     ```
  2. **选择规范化（`canonical_archive_selection`）**：
     - `selection_sig = {"f": canonical_ids(folder_ids), "a": canonical_ids(asset_ids)}`，用于 `resume_key` 轻校验与 denied 审计去重键。
  3. **子树展开与相对路径构建（`_expand_archive_targets`）**：
     - 查询 `folder_ids` 对应的 `Folder` 行与 `asset_ids` 对应的活跃 `Asset` 行（联表校验 `Project.deleted_at.is_(None)`）。若均为空 → `400 "所选目标不存在或已删除"`。
     - 校验同项目 / 同桶（跨桶 → `400 "跨项目打包暂不支持"`）。
     - 加载该项目全部 `Folder` 行到内存（`by_id`, `children_map`），**迭代去除冗余嵌套根**：若所选 `F2` 的祖先链包含另一所选 `F1`，则剔除 `F2`（避免重复入包）。
     - **选定根文件夹权限过滤**：非系统 admin 对每个顶层所选文件夹检查 `can_view`（`sensitive_folder` 不享受 `public` 直通；普通夹在 `public` 项目允许浏览但下载仍看后续 `can_download`）；不可见的敏感夹直接归入未授权不展开。
     - **迭代 BFS 展开子目录并计算 `rel_dir`**：
       - 对同级目录名先用 `sanitize_zip_segment` 清洗，再在同父级内做 `(1)` 重名去重（如 `图:` 与 `图?` 清洗后撞名 → `图_`、`图_ (1)`）。
       - 顶层根文件夹路径为 `{safe_root_name}`，其子目录路径为 `{parent_rel_dir}/{safe_child_name}`。
       - 防御历史孤儿：若遍历过程中遇到 `is_sensitive=True` 且非系统 admin 且无 `sensitive_folder#can_view`，停止展开该分支。
     - 查出所有展开目录内的活跃文件（`Asset.folder_id.in_(expanded_folder_ids)` 且 `Asset.deleted_at.is_(None)`），再合并显式传入的 `asset_ids`（若该 `asset_id` 已在展开目录中则不重复放入 ZIP 根，否则 `rel_dir = ""`）。
     - 若合并后总文件数 `== 0` → `400 "所选文件夹内没有可下载的文件"`。
  4. **快速上限初筛 + 分层 OpenFGA `can_download` 校验**：
     - **先检查各 distinct folder 的 `can_download`**（`is_system_admin` 直接全 `True`；否则对每个 `folder_id` 并发做 1 次 `permissions.check(user, "can_download", obj_type, fid)`，并发受限于 `asyncio.Semaphore(20)`）。
     - 对文件夹 `can_download == True` 的资产：直接归入 `allowed`（由 OpenFGA 推导规则 `store.fga.yaml:160` 数学保证等价）。
     - 在此节点先做一次快速熔断：若已确认 `allowed` 数量 `> settings.archive_download_max_files` → 立即抛 `400 f"所选内容包含超过 {max_files} 个文件，超出单次打包上限，请分目录或分批下载"`（省去无意义的后续检查）。
     - 对文件夹 `can_download == False` 的残留资产：若残留数量超过 `max_files * 3`（极端防滥用护栏）直接限制或按 `Semaphore(20)` 分批做单资产 `asset#can_download` 检查，允许单文件 `explicit_downloader` 依然生效；未通过者归入 `denied_ids`。
     - 最终检查：`len(allowed) == 0` → 写 denied 审计并抛 `403 "所选内容均无下载权限"`；`len(allowed) > settings.archive_download_max_files` → 抛 `400`；折算体积检查（单文件 > `max_bytes` → 400 `"包含超过 10GB 的单个文件，请单独下载该文件"`；合计 > `max_bytes` → 400 `"合计体积超出单次打包上限(10GB)，请分目录或分批下载"`）。
  5. **空子目录保留规则**：
     - 仅保留满足「该目录 `can_download == True`（或 `is_system_admin`）且该目录及其后代中无已入包文件」的 `rel_dir` 进 `empty_dirs`（最多保留 500 个空目录条目），避免泄露无下载权限子目录的结构。
  6. **ZIP 下载文件名生成**：
     - 仅选 1 个文件夹且无散选文件：`f"{sanitize_zip_segment(root_folder.name, 'folder')}_{YYYYMMDD-HHMM}.zip"`。
     - 多个文件夹或混合选集：`f"打包下载_{len(folder_ids)}个文件夹_{len(asset_ids)}个文件_{YYYYMMDD-HHMM}.zip"`（某类为 0 时省略对应段）。

#### 10. `[修改]` `material-storage/api/app/routers/folders.py`
- **新增端点**：`POST /api/v1/folders/archive-download-link`（`response_model=ArchiveDownloadLinkOut`）。
- **核心流程**（与 `assets.py:2311-2434` 六步机制完全同构）：
  - **轮询路径（带 `resume_key`）**：读取 `batchzip:job:{user}:{rk}` 轻校验 `selection_sig` → `head` 探测缓存 → 命中且 `< 6h` 时全量复检并按需收敛新 key 签发 `ready`（同时写一条聚合 `signed_url_issued` 审计，含 `kind: "archive_zip"`、`folder_ids`、`asset_count`）→ miss 时检查 `batch_fail_key` / 锁闸 → 需要重派时确保 `batch_manifest_key(rk)` 存在（过期则重建）再 enqueue `generate_archive_download_zip`。
  - **首次创建路径**：全量 `_expand_archive_targets` + 权限/上限校验 → 计算 `key = compute_archive_key(...)` → 写 `batchzip:job:{user}:{key}` + `batchzip:manifest:{key}`（TTL 3600s）→ `head` 命中直接 `ready`，未命中经 `_archive_dispatch` 原子抢锁并 enqueue `generate_archive_download_zip`。

---

### 5.4 前端 API Hooks 与类型（Frontend）

#### 11. `[修改]` `material-storage/web/src/api/types.ts`
- **新增类型**：
  ```ts
  export interface FolderSearchResult {
    id: string;
    project_id: string;
    project_name: string;
    parent_folder_id: string | null;
    name: string;
    is_sensitive: boolean;
    path_names: string[];
    path_ids: string[];
    direct_file_count: number;
    created_at: string;
    updated_at: string;
  }
  ```

#### 12. `[修改]` `material-storage/web/src/api/hooks.ts`
- **新增 hook**：`useSearchFolders(q: string | null)`（镜像 `useSearchAssets` `:572-576`，`GET /api/v1/folders/search`, `params: { q }`, `queryKey: ['search-folders', q]`）。

#### 13. `[修改]` `material-storage/web/src/lib/asset-download.ts`
- **新增归档打包请求封装**：
  ```ts
  export interface ArchiveDownloadBody {
    folder_ids?: string[];
    asset_ids?: string[];
    as_attachment?: boolean;
    resume_key?: string;
    retry?: boolean;
  }

  export interface ArchiveDownloadResult {
    status: 'ready' | 'packing' | 'failed';
    key: string;
    url?: string;
    expires_in?: number;
    filename: string;
    total_files: number;
    skipped_no_permission_count: number;
    skipped_no_permission: string[];
    skipped_missing_count: number;
    livp_raw_count: number;
    retry_after_seconds?: number;
  }

  export async function postArchiveDownloadLink(
    body: ArchiveDownloadBody,
  ): Promise<ArchiveDownloadResult> {
    return (await http.post<ArchiveDownloadResult>('/api/v1/folders/archive-download-link', body)).data;
  }
  ```

#### 14. `[新增]` `material-storage/web/src/hooks/use-archive-download.ts`
- **改动目的**：把现有 `ProjectDetailPage.tsx:238-406` 中复杂的两段式 FSA + 3s 轮询 + 失败重试复用 handle + 429/403/400 分流逻辑抽离并升级为统一支持「整夹 / 多选文件夹+文件 / 纯多选文件」的自定义 hook。
- **核心逻辑**：
  1. 若仅有纯文件选集且数量 `<= 100` 且无需目录结构：可选走原 `postBatchDownloadLink`，或统一走 `postArchiveDownloadLink`（**推荐**：纯文件 ≤100 仍可走 `postArchiveDownloadLink`——当 `folder_ids=[]` 时后端把文件放 ZIP 根，前端只需维护一套打包链路；且 `postBatchDownloadLink` 保留导出不破坏兼容）。
  2. 触发前校验：单文件夹且 `subtree_file_count === 0` 时前端提前 `message.info('该文件夹为空，无可下载文件')`（仍由后端兜底）；预估文件数 `> 20` 时弹 `modal.confirm` 确认。
  3. **Chromium FSA 手势窗口保护**：点击确认后**第一时间**调用 `pickSaveTarget(suggestedZipName)` 获取 `FileSystemFileHandle`，在 `DownloadProvider` 添加 placeholder 任务（`note: '正在打包目录…'`），随后进入 3s 轮询；轮询上限 `bulkPollCapMs(estBytes)`（文件夹场景按 `subtree_file_count * BULK_UNLOADED_EST_BYTES` 估算，封顶 900s）。
  4. **卸载安全**：内置 `AbortController` / `unmountedRef`，组件卸载时不更新局部 React state（已启动的 `streamToHandle` 归全局 `DownloadProvider` 管理，不因切页中断！）。
  5. **跳过与失败提示**：`skipped_no_permission_count > 0`、`skipped_missing_count > 0`、`livp_raw_count > 0` 分别聚合弱提示；`failed` 时弹出带「重试」按钮的错误通知并复用已选 `handle`。

---

### 5.5 前端 PC 项目详情页重构（Frontend）

#### 15. `[新增]` `material-storage/web/src/components/ProjectExplorerBreadcrumb.tsx`
- **职责**：PC 项目详情页顶部路径面包屑栏。
- **核心逻辑**：
  - 输入：`project: Project | undefined`、`folders: Folder[]`、`activeFolderId: string | null`、`activeFolder: Folder | undefined`、`onNavigateRoot: () => void`、`onNavigateFolder: (fid: string) => void`。
  - **路径构建（迭代 + 防环）**：用 `Map<string, Folder>` 从 `activeFolderId` 沿 `parent_folder_id` 向上回溯至 `null`（加 `visited` 集合防环），反转得到 `[rootFolder, ..., currentFolder]`。
  - **返回上一级按钮**：当 `activeFolderId != null` 时左侧渲染「返回上一级」图标按钮（有父夹则跳父夹，一级夹则返回项目根 `/projects/:projectId`）。
  - **超长层级自动折叠**：
    - 总段数（含项目根）`<= 5`：全量渲染 `项目列表 / <项目名> / <级1> / <级2> / <当前级>`。
    - 总段数 `> 5`：渲染 `项目列表 / <项目名> / <级1> / [...] / <父级> / <当前级>`；点击 `...` 弹出 AntD `Dropdown` 菜单，按层级缩进列出被折叠的所有中间目录，支持点击直达任意中间层！
  - 右侧辅信息区：处于文件夹内时展示 `SENSITIVE` 徽标与 `MyFolderPerms` 权限 chips（项目根不显示单夹权限 chips）。

#### 16. `[新增]` `material-storage/web/src/components/ExplorerToolbar.tsx`
- **职责**：PC 顶部双态工具栏（容器级操作 + 勾选动态批量条 + 三视图切换）。
- **布局设计**：
  - **左区**：
    - 全选 Checkbox：作用于当前页可见的「直接子文件夹（第 1 页）+ 当前页文件」；精确计算 `checked` 与 `indeterminate`。
    - 计数文案：未选时 `共 X 个文件夹，Y 个文件`（项目根为 `共 X 个文件夹`）；已选时 `已选 A 个文件夹、B 个文件` + `取消选择` 文字按钮。
  - **中区（勾选后动态出现批量操作条）**：
    - 任选 ≥1 项（文件夹或文件）：`打包下载`（调 `useArchiveDownload`；若仅单选 1 个文件则直接调单文件 `downloadAsset`）。
    - 仅选 1 项时：展示轻量快捷按钮 `详情`（打开右侧属性/权限 Drawer，提升非右键用户的可发现性）。
    - 仅选文件（`selectedFolderIds.length === 0 && selectedAssetIds.length > 0`）：`打标`、`前缀`、`移动`、`删除`（按现有权限门控禁用并给 Tooltip）。
    - 仅选单个文件夹（`selectedFolderIds.length === 1 && selectedAssetIds.length === 0`）：`重命名`、`移动`、`权限`、`删除`（均与右键菜单共用同一套回调）。
    - 混合勾选（同时含文件夹与文件）：仅启用 `打包下载`，其余文件专属批量操作（打标/前缀/移动/删除）隐藏或禁用并提示「批量编辑请仅勾选文件」，避免误操作语义歧义。
  - **右区（固定容器级操作）**：
    - `FolderViewModeSwitch`（详情 / 小图 / 大图；项目根同样支持在详情列表与大小图标卡片之间切换！）
    - `新建文件夹`（项目根需 `canUploadProject`；文件夹内需 `!folder.is_sensitive && folder.my_can_upload`，敏感夹禁用并提示「敏感目录不支持嵌套子目录」）
    - `上传`（主按钮；项目根禁用并提示「请先进入文件夹再上传」；文件夹内受 `folder.my_can_upload` 门控）
    - `刷新`（同时 invalidate/refetch `folders` 与 `assets`）
    - `回收站`（仅文件夹内且 `canSeeTrash` 显示，带 `trashCount` 徽标）
    - `成员`（打开 `ProjectMembersDrawer`）
    - `删除项目`（仅 `canDeleteProject` 显示，带 `Popconfirm`）

#### 17. `[新增]` `material-storage/web/src/components/ExplorerContextMenu.tsx`
- **职责**：全页单实例受控右键悬浮菜单，支持 4 种目标上下文：`folder`、`asset`、`multi`、`blank`。
- **定位与生命周期**：
  - 使用 `createPortal(..., document.body)` 渲染固定定位（`position: fixed; z-index: 1200`）的 AntD `Menu` 卡片（复用 `--ms-surface`、`--ms-hairline`、`--ms-shadow-md` 样式令牌，零额外依赖）。
  - **视口边缘碰撞修正**：挂载后通过 `useLayoutEffect` 读取菜单 `getBoundingClientRect()`，若 `x + width > innerWidth - 8` 则向左翻转，若 `y + height > innerHeight - 8` 则向上翻转，确保靠近右下角右键永不裁切。
  - **自动关闭监听**：点击菜单外任意位置（`mousedown`）、按 `Escape`、容器滚动（`scroll` capture）、窗口 `resize` / `blur` 时自动关闭，卸载时完整清理所有事件监听。
- **右键联动选中规则**：
  - 右键某文件夹 `f`：
    - 若 `selectedFolderIds.includes(f.id)` 且总选中数 `>= 2` → 弹出 `multi` 批量菜单。
    - 否则 → 切换为单选 `[f.id]`（清空 `selectedAssetIds`），弹出 `folder` 单体菜单。
  - 右键某文件 `a`：
    - 若 `selectedAssetIds.includes(a.id)` 且总选中数 `>= 2` → 弹出 `multi` 批量菜单。
    - 否则 → 切换为单选 `[a.id]`（清空 `selectedFolderIds`），弹出 `asset` 单体菜单。
  - 右键空白区 → 不清空现有选择，弹出 `blank` 菜单（`新建文件夹` / `上传文件` / `刷新` / `视图切换`）。
- **四类菜单项完整清单**：
  - **文件夹单体 (`folder`)**：
    1. `打开`（进入文件夹）
    2. `下载文件夹 (ZIP)`（`subtree_file_count === 0` 时禁用并提示空目录）
    3. 分割线
    4. `新建子文件夹`（仅非敏感夹且当前上下文有上传权）
    5. `重命名`（调用 `setRenameTarget(f)`）
    6. `移动到`（非敏感夹，调用 `setMoveTarget(f)`）
    7. `分享文件夹`（调用 `ShareModal` `target={{ kind: 'folder', id: f.id, name: f.name }}`）
    8. `属性与权限管理`（滑出 `FolderInspectorDrawer`）
    9. 分割线
    10. `删除文件夹`（danger 样式；`subtree_file_count > 0 || hasChildFolders` 时禁用并说明需先清空；点击走 `Modal.confirm`）
  - **文件单体 (`asset`)**：
    1. `预览`（打开 `AssetPreviewModal`）
    2. `下载`（调用 `downloadAsset`）
    3. `下载源文件 (.livp)`（仅 `isLivpAsset(a)` 显示）
    4. 分割线
    5. `查看详情 / 编辑标签与备注`（滑出 `FolderInspectorDrawer` 文件态）
    6. `打标` / `修改前缀` / `移动到`（受权限门控）
    7. `分享`（调用 `ShareModal` `target={{ kind: 'asset', ... }}`）
    8. `申请下载权限`（仅 `!folder?.my_can_download` 时显示）
    9. `复制文件 ID` / `复制存储 Key`
    10. 分割线
    11. `删除`（danger 样式，受 `canDeleteFiles` 门控，点击走 `Modal.confirm`）
  - **多选批量 (`multi`)**：
    1. `打包下载所选 N 项 (ZIP)`
    2. （仅纯文件多选时显示）`批量打标` / `批量修改前缀` / `批量移动到` / `批量删除`
    3. `取消全选`
  - **空白区域 (`blank`)**：
    1. `新建文件夹`
    2. `上传文件`（仅文件夹内）
    3. `刷新`
    4. `视图：详情 / 小图 / 大图`

#### 18. `[新增]` `material-storage/web/src/components/ExplorerDetailTable.tsx` & `ExplorerFolderGrid.tsx`
- **`ExplorerDetailTable.tsx`（详情模式）**：
  - 统一数据结构 `type ExplorerRow = { key: string; kind: 'folder'; folder: Folder } | { key: string; kind: 'asset'; asset: Asset; assetIndex: number }`（`key` 使用 `f:${id}` 与 `a:${id}` 避免命名空间冲突）。
  - 第 1 页渲染 `[...childFoldersRows, ...assetRows]`；第 `page > 1` 页仅渲染 `assetRows`（顶部显示轻提示「共 N 个子文件夹，仅在第 1 页展示」并可一键回到第 1 页）。
  - **列定义**（清爽全宽，去掉原行尾下载按钮，操作收归右键）：
    1. 勾选框列（`rowSelection` 映射回 `selectedFolderIds` + `selectedAssetIds`，`preserveSelectedRowKeys: true` 保留跨页文件选中）
    2. `名称`：文件夹渲染实心/空心文件夹图标 + 名称 + `SENSITIVE` 徽标；文件渲染 `AssetThumbnail(32)` + 文件名 + 类型短签（`data-asset-id={asset.id}` 挂在 `<tr>` 上以支持深链滚动定位与高亮描边！）
    3. `大小 / 项数`：文件夹显示 `${folder.subtree_file_count} 项`（hover tooltip 显示直属与子树数）；文件显示 `fmtBytes(size_bytes)`
    4. `标签`：文件夹显示 `—`；文件以只读 `<Tag>` chips 展示（最多 4 个 + `+N`，避免表格行内嵌编辑器与单击/双击冲突；完整打标走右键/属性抽屉）
    5. `时间`：显示 `created_at` / `updated_at`（支持按当前页排序）
  - **单击 / 双击 / 右键处理**：
    - `onClick`：即时切换该行选中状态（`Checkbox` 点击自带 `stopPropagation`，双点不会冲突；双击文件时 2 次 `click` 自然正反抵消恢复原选中态，零延迟、无定时器泄漏）。
    - `onDoubleClick`：文件夹 → `onEnterFolder(folder.id)`；文件 → `onPreviewAsset(assetIndex)`。
    - `onContextMenu`：`e.preventDefault(); e.stopPropagation();` → 调用父级统一右键处理器。
- **`ExplorerFolderGrid.tsx`（小图/大图模式的子文件夹卡片区）**：
  - 当当前目录存在直接子文件夹（且在第 1 页）时，渲染于 `AssetWaterfallList` 上方，与下方瀑布流以轻量分组标题「文件夹（N）」/「文件（M）」分隔。
  - 响应式等宽网格：`small` 模式 `repeat(5, minmax(0, 1fr))`（紧凑横向卡片：大文件夹图标 + 名称 + 项数 + 敏感锁）；`large` 模式 `repeat(4, minmax(0, 1fr))`（大卡片）。
  - 交互与详情表严格一致：左上角选中对勾徽标、单击勾选、双击进入、右键弹菜单、`title={folder.name}` 悬停看全名。

#### 19. `[修改]` `material-storage/web/src/components/AssetWaterfallList.tsx` & `AssetWaterfallItem.tsx`
- **改动目的**：为小图/大图瀑布流瓦片补齐「双击预览」与「右键菜单」能力，同时保持对 `FolderDetailPage.tsx` 100% 向后兼容。
- **具体变更**：
  - 在 `AssetWaterfallList` Props 新增可选回调：
    - `onDoubleClick?: (asset: Asset, index: number) => void`
    - `onContextMenu?: (e: React.MouseEvent, asset: Asset, index: number) => void`
  - 透传至 `AssetWaterfallItem` 根节点 `<div onDoubleClick={...} onContextMenu={...}>`（注意 `onContextMenu` 调用 `e.preventDefault(); e.stopPropagation()`）。
  - 不传这两个可选 prop 时（`FolderDetailPage` 既有路径），行为与现状逐字节一致。

#### 20. `[新增]` `material-storage/web/src/components/FolderInspectorDrawer.tsx`
- **职责**：PC 端按需滑出的右侧属性/权限抽屉（`width={400}`），替代原常驻 320px `Layout.Sider`。
- **双态内容**：
  - `mode === 'asset'`：内嵌现有 `<AssetSummaryPanel selected={[asset]} me={me} folder={currentFolder} list={assetItems} listIndex={index} onListIndexChange={...} />`，完整保留预览、下载、下载源文件、分享、标签内联编辑、备注编辑、元信息。
  - `mode === 'folder'`：展示文件夹详情头（名称、敏感锁、完整路径、`minio_prefix`、直属/子树文件数、`MyFolderPerms` 权限 chips），通过 `useFolder(targetFolder.id)` 拉取实时权限：
    - 敏感夹 → 渲染 `FolderInvitePanel`（成员邀请/移除）+ folder admin 显示「生成申请链接」按钮（触发 `RequestLinkCreateModal`）
    - 一级普通夹（`parent_folder_id == null`）→ 渲染 `FolderGrantsPanel`（显式授权管理）+ folder admin 显示「生成申请链接」按钮
    - 多级子夹 → 提示「权限继承自父级目录」+ folder admin 显示「生成申请链接」按钮。

#### 21. `[修改]` `material-storage/web/src/pages/ProjectDetailPage.tsx`
- **核心改动（仅影响 PC `>=1024px` 分支，compact `<1024px` 分支零结构改动）**：
  1. **状态与 URL 单一真源**：
     - PC 端不再强制把 `/projects/:projectId` 纠正到 `folders[0]`：`activeFolderId` 在 PC 端直接等价于 `paramFolderId ?? null`（`null` = 项目根目录）；仅在 `compact` 端保留原「无 `paramFolderId` 时默认落 `folders[0]`」逻辑（通过 `const effectiveFolderId = paramFolderId ?? (compact ? folders?.[0]?.id ?? null : null)` 纯派生，消除 `useEffect` 竞态！）。
     - 若 `paramFolderId` 非空且 `folders` 加载完毕后确认该 `folderId` 不在可见列表中（被删/失权），自动 `navigate(\`/projects/${projectId}\`, { replace: true })` 回退到项目根并轻提示。
     - 文件夹导航改为 `navigate(\`/projects/${projectId}/folders/${fid}\`)`（**push 历史栈**，支持浏览器前进/后退）。
  2. **双选集状态**：
     - 拆分 `selectedFolderIds: string[]` 与 `selectedAssetIds: string[]`（原 `selectedIds` 用于文件；compact 分支继续消费 `selectedAssetIds`，零破坏）。
     - 切换目录时在 render 期重置 `page = 1`、`selectedFolderIds = []`、`selectedAssetIds = []`、`inspectorTarget = null`、`contextMenu = null`。
  3. **当前目录直接子文件夹派生**：
     - `childFolders = useMemo(() => (folders ?? []).filter(f => (f.parent_folder_id ?? null) === effectiveFolderId), [folders, effectiveFolderId])`。
  4. **PC 双击预览直连**：
     - 独立挂载 `<AssetPreviewModal open={previewIndex != null} asset={previewIndex != null ? assetItems[previewIndex] : null} list={assetItems} index={previewIndex ?? undefined} onIndexChange={setPreviewIndex} ... />`，双击文件直接打开，支持键盘 `←/→` 翻张与一键下载。
  5. **PC 搜索深链定位（`?asset=<uuid>`）**：
     - 复用 `FolderDetailPage.tsx:44-151` 的完整定位逻辑：`useSearchParams()` 读 `asset` → `useLocateAsset(effectiveFolderId, focusAssetId)` → 跳目标页 → `consumedAsset` 一次性消费 → `highlightId` 高亮 + `[data-asset-id]` `scrollIntoView` + 自动滑出该文件的 `FolderInspectorDrawer`（失败时 toast 提示「目标文件可能已被删除或移动」）。
  6. **权限安全检查（右键任意子文件夹时）**：
     - 注意 `GET /api/v1/folders` 返回的 `Folder` 列表不含单夹 `my_can_*` 字段！对于当前所在目录的直接子文件夹：
       - **在文件夹内部时**（普通夹）：依据 OpenFGA 继承规则，子文件夹的 `can_upload`/`can_admin`/`can_download` 至少不弱于当前父夹 `folder.my_can_*`，可用父夹权限做菜单项初态展示，后端仍强制校验。
       - **在项目根目录时**（一级夹）：普通夹用 `project.my_roles`（`admin`/`uploader`/`downloader`）及 `me.is_system_admin` 派生按钮显隐，敏感夹（或不确定精确权限的一级显式授权夹）打开 `FolderInspectorDrawer` 时由 `useFolder(targetFolder.id)` 拉取精确权限，且右键「删除文件夹」前若 `target.subtree_file_count > 0 || hasChildFolders(target.id)` 直接客户端置灰阻止无效删除，确认提交时由后端 `DELETE /folders/{id}` 做最终回收站与权限兜底。
  7. **主区域渲染（替代原三栏 `Layout` `:1157-1500`）**：
     - 单栏容器（固高 `calc(100vh - 56px - 32px - 40px)`，全宽 `maxWidth: 1480`）：
       - 顶部：`ProjectExplorerBreadcrumb`
       - 次顶：`ExplorerToolbar`
       - 中间滚动区（绑定空白区 `onContextMenu`）：
         - `viewMode === 'detail'`：`ExplorerDetailTable`
         - `viewMode !== 'detail'`：`ExplorerFolderGrid`（有子夹且 page===1）+ `AssetWaterfallList`（非项目根）
         - 项目根无任何文件夹时：展示友好空态（「本项目还没有文件夹」+ 新建第一个文件夹 / 申请 sensitive 目录）。
       - 底部钉底 `Pagination`（仅文件夹内且 `assetTotal > ASSETS_PAGE_SIZE` 时展示）。
     - 伴随挂载：`ExplorerContextMenu`、`FolderInspectorDrawer`、`AssetPreviewModal`、`ShareModal`（支持 folder 与 asset）及既有业务弹窗。

---

### 5.6 前端 PC 全局搜索改造（Frontend）

#### 22. `[修改]` `material-storage/web/src/pages/SearchPage.tsx`
- **具体变更**：
  1. 并行调用 `useSearchFolders(debounced.trim() || null)` 与 `useSearchAssets(debounced.trim() || null)`。
  2. 更新输入框 placeholder 为 `"搜文件夹 / 文件名 / 标签 / 备注 — 跨全部有权限的目录…"`。
  3. 增加结果类型切换器（AntD `Segmented`：`全部` / `文件夹 (N)` / `文件 (M)`，状态存局部 state 或 URL `?tab=`，默认 `全部`）。
  4. **文件夹结果区块**（展示在文件结果上方）：
     - 每张文件夹卡片展示：文件夹图标（敏感夹带锁与 accent 色）、关键词高亮的 `f.name`、完整所属路径（`${f.project_name} / ${f.path_names.slice(0, -1).join(' / ')}`）、`${f.direct_file_count} 个直接文件` 徽标。
     - **点击文件夹卡片**：直接 `navigate(\`/projects/${f.project_id}/folders/${f.id}\`)` 跳转到对应项目的对应文件夹层级！
  5. **PC 文件结果「在文件夹中查看」统一跳转**（`:262`）：
     ```ts
     onClick={() => navigate(
       compact
         ? `/folders/${focused.folder_id}?asset=${focused.id}`
         : `/projects/${focused.project_id}/folders/${focused.folder_id}?asset=${focused.id}`
     )}
     ```
  6. 汇总统计文案更新为：`找到 X 个文件夹、Y 个文件`；仅两者皆空时展示空态。

#### 23. `[修改]` `material-storage/web/src/components/AppHeader.tsx`
- **改动位置**：`CommandPalette`（`:332-527`）。
- **具体变更**：
  1. 新增 `const { data: folderHits } = useSearchFolders(debounced || null);`（`:351` 旁）。
  2. 「搜全部结果」入口文案更新为 `搜全部文件夹与文件:「${debounced}」`，右侧汇总 `${folderHits.length} 夹 / ${searchHits.length} 文件`。
  3. 在文件命中列表上方插入最多 5 条**匹配文件夹**选项（`key: \`f-${f.id}\``）：展示文件夹图标 + 文件夹名 + `project_name / 上级路径`（截断），点击或回车直达 `/projects/${f.project_id}/folders/${f.id}`。
  4. 保持原有文件命中（最多 6 条）、项目名客户端匹配、内置快捷跳转项不变。

---

## 6. 边界条件、异常处理与防新 Bug 设计

对照 `qplan2` 防新 Bug 六维清单逐项落实：

| 维度 | 潜在风险 / 边界场景 | 方案内置防护措施 |
| --- | --- | --- |
| **1. 调用方全覆盖** | 1. `GET /assets/search` 有 Flutter App / `ms-mcp` / Web 三方调用。<br>2. `POST /assets/batch-download-link` 有 2031 行单测锁定 100 上限与扁平结构。<br>3. `AssetWaterfallList` 被 `FolderDetailPage` 复用；`FolderTree` 被 compact 与 3 个弹窗复用。 | 1. 文件夹搜索走新端点 `GET /folders/search`，不动 `/assets/search` 返回结构。<br>2. 整夹/混合打包走新端点 `POST /folders/archive-download-link`，原端点原封不动。<br>3. `AssetWaterfallList` 新 props 全部可选；不删除/不破坏 `FolderTree` 与 `AppBreadcrumb`。 |
| **2. 状态与数据一致** | 1. 混合勾选文件夹与文件时，误将 folder UUID 传给文件删除/移动/打标接口。<br>2. 右键删除当前正在查看的文件夹或目录被他人删除导致幽灵态。<br>3. 打包期间目录改名/移动或文件被软删导致缓存错乱。<br>4. 单击勾选与双击预览/进入冲突闪烁。 | 1. 前端严格分离 `selectedFolderIds` 与 `selectedAssetIds`，文件类批量弹窗只收 `selectedAssetIds`。<br>2. 删夹成功或 `folders` 刷新发现当前 `paramFolderId` 消失时自动回跳父夹或项目根并清选。<br>3. `compute_archive_key` 纳入 `(asset_id, rel_dir)` 与 `empty_dirs`，目录结构变化自然换 key；worker 逐文件短会话重查 `Asset`，已删文件自动跳过。<br>4. Checkbox 点击 `stopPropagation` 独立响应；行/卡双击的 2 次 click 自然抵消回原选中态，零延迟无定时器竞态。 |
| **3. 边界与异常输入** | 1. FastAPI 路由 `/folders/search` 与 `/{folder_id}` 顺序冲突。<br>2. 目录深达 30–1000 层导致面包屑挤压或后端递归栈溢出。<br>3. 文件夹名含 Windows 非法字符（`: / \ ? *`）、保留名（`CON`）或 `..` 路径穿越；同父级清洗后重名。<br>4. 文件夹为空 / 超过 1000 文件 / 超 10 GiB / 单文件 > 10 GiB。<br>5. 右键菜单靠近屏幕右侧或底部溢出。<br>6. 跨用户/同用户并发点击打包或超 60s nginx 阻塞。 | 1. `/folders/search` 严格定义在 `/{folder_id}` 之前。<br>2. 面包屑 >5 级自动折叠中间段为下拉菜单；后端 BFS/DFS 全迭代 + SQL CTE `depth < 64`。<br>3. `sanitize_zip_segment` 清洗非法字符/保留名/拦截 `.` `..` + 同级 `(1)` 去重。<br>4. 前端预判空夹 + 后端精准返回 400 双文案（超文件数/超总体积/单文件超限/空夹），不产空包。<br>5. `ExplorerContextMenu` 挂载后 `useLayoutEffect` 测量并钳位至视口内。<br>6. 异步 worker + presigned URL 架构完全绕开 `/api/v1/` 60s 传输超时；共享 Redis 双锁 + `_PACK_SEMAPHORE(2)`。 |
| **4. 老数据与向后兼容** | 1. 历史数据中存在「敏感夹下嵌套普通子夹」的 FGA 孤儿。<br>2. 已逻辑删除项目的资产/文件夹出现在搜索结果。<br>3. 已有旧书签链接 `/projects/:id`、`/folders/:id?asset=...`。<br>4. 生产混合部署窗口（新旧代码/迁移顺序）。 | 1. 文件夹搜索向上 CTE 发现祖先含未授权 `sensitive_folder` 直接剔除；打包分层 FGA 对孤儿返回 `False` 零泄露；新版前端禁在敏感夹下建子夹。<br>2. `folders/search` 与 `assets/search` 均强加 `Project.deleted_at.is_(None)`。<br>3. 所有既有路由全部保留兼容。<br>4. 迁移 `0027` 为纯增量索引，先迁移再发代码或先发代码（仅稍慢）均无破坏性；worker 需与 API 同步重启以注册 `generate_archive_download_zip`。 |
| **5. 生命周期与资源** | 1. 打包轮询途中用户切页/关闭组件导致卸载后 setState 或幽灵弹窗。<br>2. 右键菜单全局事件监听泄漏。<br>3. 大目录打包 worker 占用 DB 连接池或临时盘泄漏。 | 1. `useArchiveDownload` 持 `AbortController` + `unmountedRef` 卸载终止轮询；实际流式落盘交由全局 `DownloadProvider` 不受切页影响。<br>2. `ExplorerContextMenu` 所有 `window`/`document` 监听在 `useEffect` cleanup 严格移除。<br>3. Worker 沿用逐资产短会话（零 idle-in-transaction）、`_INFLIGHT` 60s 宽限、60s 延迟清理 + 6h 启动兜底清扫。 |
| **6. 存量路径防回归** | 1. Compact `<1024px` 项目详情页可能因共享 state 改动受损。<br>2. `FolderDetailPage`（`/folders/:id`）三视图可能被 `AssetWaterfallList` 改动破坏。<br>3. `ProjectDetailPage` hooks 数量在 compact / desktop 间切换触发 React Hook 违规报错。 | 1. 所有新 hooks 严格置顶于 `if (compact)` 之前声明；compact 分支 JSX 与交互保持原样。<br>2. `AssetWaterfallList` / `AssetWaterfallItem` 保持原默认行为。<br>3. 回归清单显式覆盖 compact 视图、`FolderDetailPage`、`MoveFolderModal`、`BatchMoveAssetsModal` 与 `test_batch_download_link.py`。 |

---

## 7. 分步实施计划

按依赖顺序拆分为 6 个可独立验证的步骤：

### Step 1：数据库索引迁移 + Settings 参数配置
- **改动内容**：新增 `2026_12_10_0027_folder_search_trgm_idx.py`，同步 `tables.py` `Folder.__table_args__`，在 `settings.py` 增加 `archive_download_max_files` / `archive_download_max_bytes`。
- **前置依赖**：无。
- **自检标准**：`uv run alembic heads` 仅返回单一 head `20261210_0027`；`uv run pytest tests/test_db_schema.py -v` 通过；`ruff` 与 `mypy` 通过。

### Step 2：后端全局文件夹搜索接口 + 存量删除项目过滤修复
- **改动内容**：`models/__init__.py` 新增 `FolderSearchResultOut`；`routers/folders.py` 新增 `GET /api/v1/folders/search`（置于 `/{folder_id}` 之前）；`routers/assets.py` `search_assets` 补充 `Project.deleted_at.is_(None)`；新增单测与集成测试 `tests/test_folder_search.py`。
- **前置依赖**：Step 1。
- **自检标准**：覆盖正常匹配、路径回溯、同名目录区分、sensitive 零泄露、敏感夹历史孤儿过滤、已删除项目排除、400 空查询；`ruff` + `mypy app` + `pytest` 通过。

### Step 3：后端整夹 / 混合多选打包 ZIP 服务与 Worker
- **改动内容**：`workers/batch_download.py` 扩展 `sanitize_zip_segment`、`compute_archive_key`、`batch_manifest_key`、`generate_archive_download_zip`；`workers/main.py` 注册新 job；新增 `services/archive_download.py`；`routers/folders.py` 新增 `POST /api/v1/folders/archive-download-link`；新增纯离线单测 `tests/test_archive_download_link.py`。
- **前置依赖**：Step 1。
- **自检标准**：离线单测完整覆盖单夹/多夹/混合选集、嵌套选集去重、保留相对目录与空子目录、`.livp` 目录内解包与回落、敏感夹及孤儿权限跳过、1000 文件/10GiB 超限、非法字符/路径穿越清洗、缓存命中与 `resume_key` 轮询、`cleanup_batch_zips` 兼容；存量 `tests/test_batch_download_link.py` 全绿；`ruff` + `mypy app` 通过。

### Step 4：前端共享基础设施（类型、Hooks、归档下载编排、瀑布流回调扩展）
- **改动内容**：修改 `api/types.ts`、`api/hooks.ts`、`lib/asset-download.ts`；新增 `hooks/use-archive-download.ts`；扩展 `AssetWaterfallList.tsx` / `AssetWaterfallItem.tsx` 可选 `onDoubleClick` & `onContextMenu`。
- **前置依赖**：Step 2、Step 3（契约锁定即可并行编码）。
- **自检标准**：`pnpm exec tsc -b` 与 `pnpm lint` 零报错零警告。

### Step 5：前端 PC 项目详情页网盘化组件与页面整合
- **改动内容**：新增 `ProjectExplorerBreadcrumb.tsx`、`ExplorerToolbar.tsx`、`ExplorerContextMenu.tsx`、`ExplorerDetailTable.tsx`、`ExplorerFolderGrid.tsx`、`FolderInspectorDrawer.tsx`；改造 `ProjectDetailPage.tsx` PC 桌面分支（含 `?asset=` 深链定位与双击预览直连），保持 compact 分支完整不变。
- **前置依赖**：Step 4。
- **自检标准**：`pnpm build` 与 `pnpm lint` 通过；手工核验 PC 根/子目录切换、多层折叠面包屑、三视图切换、单击勾选/双击进入与预览、四态右键菜单、右侧属性/权限抽屉、整夹与混合打包下载、浏览器前进后退、`<1024px` 视口切换无 Hook 报错。

### Step 6：前端 PC 全局搜索改造（`/search` + `⌘K` 命令面板）
- **改动内容**：修改 `pages/SearchPage.tsx` 与 `components/AppHeader.tsx`（`CommandPalette`），接入 `useSearchFolders`、文件夹高亮与路径展示、点击跳项目对应层级、PC 文件「在文件夹中查看」跳 `/projects/:pid/folders/:fid?asset=:aid`。
- **前置依赖**：Step 4、Step 5。
- **自检标准**：`pnpm build` 与 `pnpm lint` 全绿；端到端验证搜索文件夹 → 跳转目标层级 → 面包屑正确展示完整路径 → 搜索文件 → 跳项目详情页自动翻页高亮并展开详情。

---

## 8. 测试与验收方案

### 8.1 新增功能测试用例

| 编号 | 模块 | 场景（正常 + 边界/异常） | 预期结果 |
| --- | --- | --- | --- |
| T1 | 面包屑导航 | 连续双击进入 8 层深目录 | 面包屑自动折叠中间段为 `...`，当前目录与父目录完整可读；点 `...` 下拉或任意祖先项可精准跳转；浏览器前进/后退正常。 |
| T2 | 单击/双击手势 | 详情/小图/大图三视图分别单击文件夹/文件、双击文件夹、双击文件 | 单击即时勾选（带计数与批量条）；双击文件夹进入内容并清空选集；双击文件直接弹出 `AssetPreviewModal` 且支持 `←/→` 切张、不残留错误勾选。 |
| T3 | 右键悬浮菜单 | 右键未选中文件夹、右键未选中文件、多选后右键已选项、右键空白区、屏幕右下角右键 | 分别弹出对应上下文菜单；多选右键作用于整个选集；右下角右键自动向左上翻转不溢出视口；滚动/`Esc`/点外部自动关闭。 |
| T4 | 右侧属性/权限抽屉 | 右键文件选「详情/打标」、右键敏感夹/一级普通夹选「属性与权限」 | 右侧 `Drawer` 平滑滑出，可正常打标/改备注/邀请敏感夹成员/管理一级授权/生成申请链接，关闭后恢复全宽视野。 |
| T5 | 整夹打包 ZIP | 右键含多层子目录、空子目录、同名文件、`.livp` 文件的文件夹选「下载文件夹」 | 异步打包并下载 ZIP；解压后完整保留 `文件夹名/子目录/...` 层级、空子目录与解包后的 `.jpg/.mp4`，无 Windows 非法字符报错。 |
| T6 | 混合多选打包 | 同时勾选 2 个文件夹 + 3 个文件点击「打包下载」或右键「打包下载」 | 生成单个 ZIP，选中文件夹各自保结构、散选文件置于 ZIP 根；二次重复点击 6h 内秒命中缓存。 |
| T7 | 打包边界异常 | ① 空文件夹打包 ② 超 1000 文件或超 10 GiB ③ 含部分无 `can_download` 文件 ④ 同时发起第二个打包 ⑤ 打包中切页 | ① 明确提示无文件不产空包 ② 返回 400 精准超限提示 ③ 跳过无权限文件且不泄露敏感文件名 ④ 429 提示已有任务进行中 ⑤ 轮询取消无报错、已开始写盘在全局任务中心继续完成。 |
| T8 | 全局文件夹搜索 | 在 `/search` 与 `⌘K` 搜索多项目同名文件夹（如「精修」）、深层目录、敏感夹（有权限/无权限）、已删除项目目录 | 有权限文件夹命中并带完整项目+路径面包屑，点击直达 `/projects/:pid/folders/:fid`；无权限敏感夹及历史敏感夹孤儿零泄露；已删除项目不出现。 |
| T9 | PC 文件搜索定位 | 在 PC `/search` 点文件 → 「在文件夹中查看」（文件位于第 3 页） | 跳 `/projects/:pid/folders/:fid?asset=:aid`，自动翻到第 3 页、滚动高亮该文件并展开右侧详情抽屉；刷新可重放，非法/已删 UUID 友好提示不崩溃。 |

### 8.2 存量功能回归检查清单

- [ ] **Compact 移动端 Web（`<1024px`）**：访问 `/projects/:pid`、打开左侧树 Drawer、卡片勾选/批量操作、点击卡片开底部详情 Drawer、搜索页「在文件夹中查看」跳 `/folders/:fid?asset=...` 均无变化。
- [ ] **桌面 ↔ 移动动态缩放窗口**：从 `1400px` 缩到 `900px` 再拉回 `1400px`，无 React Hook 数量不一致崩溃。
- [ ] **独立文件夹页（`/folders/:fid`）**：三视图切换（详情/小图/大图）与点击开底部详情 Drawer 无变化。
- [ ] **文件夹树其他消费方**：`MoveFolderModal`、`BatchMoveAssetsModal`、`BaiduNewTaskModal` 选夹正常。
- [ ] **后端存量契约**：`GET /api/v1/assets/search` 响应结构不变（Flutter App 与 `ms-mcp` 兼容）；`POST /api/v1/assets/batch-download-link` 2031 行单测全绿；`DELETE /folders/{id}` 等 `mcp_gate` 规则无变动。

### 8.3 自动化校验命令

> 注意：按 `CLAUDE.md` 约定，默认不在本地开发机启动 Docker 集成栈，离线单测与静态检查在本地跑，容器集成测试统一在 shserver 验证机 / hh2 dev 执行。

**Backend（`material-storage/api/`）**：
```bash
uv run ruff check .
uv run mypy app
uv run pytest tests/test_db_schema.py tests/test_batch_download_link.py tests/test_archive_download_link.py tests/test_folder_search.py tests/test_download_attachment.py -v
# 容器内（shserver / hh2 dev，先清 Redis 限流锁）
docker exec ms-api pytest tests/test_search_labels.py tests/test_folder_file_counts.py tests/test_folder_rename_move.py tests/test_v4_permissions.py -v
```

**Frontend（`material-storage/web/`）**：
```bash
pnpm exec tsc -b
pnpm lint
pnpm build
```

---

## 9. 风险评估与回滚方案

### 9.1 主要风险与缓解

| 风险 | 等级 | 缓解措施 |
| --- | --- | --- |
| **大目录打包占满 worker 临时盘或超时** | 中 | 复用现有 `_PACK_SEMAPHORE(2)`（全局最多 2 路并行）+ `archive_download_max_bytes` 默认 10 GiB 护栏 + 1740s 自管 deadline + 60s 延迟清理与启动清扫；大体积目录由参数化配置随时可调降。 |
| **OpenFGA `list_objects` 条数截断（已知存量 F9）** | 低-中 | 与现行 `assets/search` 同属系统级已知限制（`CLAUDE.md:219-220`）；本方案不扩大其影响面，且在目录极多时记录 warning 日志便于后续专项治理。 |
| **用户习惯切换摩擦（左树消失、单选右栏改为抽屉）** | 中 | 面包屑内置「返回上一级」与中间路径下拉；勾选单条时顶栏同步提供「详情」快捷按钮（不强制只靠右键发现）；空白区与条目右键菜单均配清晰图标与快捷键提示。 |
| **生产部署顺序错误导致 worker 找不到新 job** | 中 | `ms-worker` 必须与 `ms-api` 同步重启（若改 `.env` 新上限参数须 `--force-recreate`）；按 `CLAUDE.md` 规范顺序执行：`deploy_lan.sh` → `alembic upgrade head` → `restart ms-api ms-worker` → 同步前端 SPA 静态包。 |

### 9.2 回滚方案

1. **代码与前端回滚**：本次为纯增量后端接口（`/folders/search`、`/folders/archive-download-link`）与前端 PC 视图替换，直接回退 git commit、重新 build SPA 并重启 `ms-api` / `ms-worker` 即可秒级恢复旧三栏界面。
2. **数据库回滚**：迁移 `20261210_0027` 仅新增两枚只读查询索引，**回滚代码无需执行 `alembic downgrade`**（索引保留对旧代码完全透明无害；如需彻底清理可随时 `alembic downgrade 20261204_0026`）。
3. **MinIO / Redis 残留数据**：已生成的归档 ZIP 与原有批量包同形态（`derivatives/batch/{16hex}.zip` + `kind=batch_download_zip`），旧版 `cleanup_batch_zips` cron 照常在 6 小时后自动清零；Redis `batchzip:manifest:*` 自带 3600s TTL 自动过期，零人工清理成本。
