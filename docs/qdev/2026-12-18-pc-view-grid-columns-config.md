# PC 端视图展示配置（小图/大图每行数量本地配置）实施方案

- 日期：2026-12-18
- 状态：待评审 / 待实施
- 涉及范围：`material-storage/web`（纯前端改动，零后端 / 零数据库变更）

---

## 1. 背景与目标

### 1.1 需求背景
当前系统 PC 端在浏览文件夹内容时，支持「详情 / 小图 / 大图」三视图模式，其中小图瀑布流固定 5 列、大图瀑布流固定 2 列（项目详情页上方的子文件夹网格固定小图 5 列 / 大图 4 列）。不同尺寸显示器及不同挑片场景下，用户希望自定义小图和大图模式下每行展示的列数。

### 1.2 目标清单（可量化 / 可验证）
1. 在 `/ms-static/web/settings`（`SettingsPage.tsx`）新增「**视图展示配置**」区块（仅 PC 视口显示，compact `<1024px` 视口隐藏），提供：
   - **小图模式每行数量**：整数输入框，范围 `1–20`，默认 `5`；
   - **大图模式每行数量**：整数输入框，范围 `1–20`，默认 `2`；
   - **恢复默认**按钮：一键重置为小图 `5` / 大图 `2`（当前已是默认值时置灰禁用）。
2. 配置内容**仅存本地浏览器 `localStorage`**，不调用后端接口、不写入数据库；修改后**实时落盘生效**，支持同标签页及跨标签页自动同步。
3. **两处 PC 瀑布流页均生效**：
   - 项目详情页（`ProjectDetailPage`）PC 桌面分支的 `AssetWaterfallList` 与上方子文件夹卡片区 `ExplorerFolderGrid`；
   - 独立文件夹详情页（`FolderDetailPage`）PC 桌面分支的 `AssetWaterfallList`。
4. **列数分级自适应紧凑视觉**：列数 `≤ 6` 时保持现有间距与角标尺寸像素级不变；列数处于 `7–12` 与 `13–20` 区间时自动收窄网格间距并微缩角标/图标/内边距，避免大列数下瓦片与文件夹卡片拥挤遮挡。

### 1.3 非目标（明确本次不做）
- 不改动后端 API（`/api/v1/me/preferences`）与数据库表结构；
- 不改变移动端（`compact < 1024px`）列表布局（移动端恒为 `AssetCardList` 详情视图）；
- 不改变 PC 端「详情」模式（`ExplorerDetailTable` / `AssetCardList`）与每页分页大小（`ASSETS_PAGE_SIZE = 30`）；
- 不在项目详情页/文件夹页工具栏新增快捷调列数控件（配置入口统一收口在 `/settings`）；
- 不强制限制「小图列数 ≥ 大图列数」，两个数值各自独立在 `1–20` 范围内自由配置。

---

## 2. 现状调研与代码依据

### 2.1 相关链路与代码位置

| 模块 / 文件 | 现状与关键行号 |
| --- | --- |
| `material-storage/web/src/hooks/use-view-mode.ts` | PC 三视图模式（`'detail' \| 'small' \| 'large'`）持久化在 `localStorage`（key: `ms-pc-folder-view-mode`，L12），采用 `try/catch` 读写 + 非法值回落默认值的范式（L17–L39）。 |
| `material-storage/web/src/components/AssetWaterfallList.tsx` | PC 瀑布流容器，当前写死 `const cols = variant === 'small' ? 5 : 2;`（L61）；贪心最短列分桶 `useMemo`（L65–L77）；loading 占位骨架（L79–L112）与正文网格（L121–L148）均使用 `repeat(${cols}, minmax(0, 1fr))` 且 `gap: 12`。 |
| `material-storage/web/src/components/AssetWaterfallItem.tsx` | 单资产瓦片，图标/角标/浮层尺寸目前仅按 `variant` 区分（`FileText` 32/48px L201、选中对勾 22px L208–L214、媒体角标 22/26px L120/L222–L252、hover 文件名浮层 L263–L276）。 |
| `material-storage/web/src/components/ExplorerFolderGrid.tsx` | 项目详情页小图/大图模式下的置顶子文件夹卡片区，当前写死 `const cols = mode === 'small' ? 5 : 4;`（L39）、`gap: 12`（L57），卡片为横向 flex 布局（L122–L186）。**注意**：L38 有早退 `if (folders.length === 0) return null;`。 |
| `material-storage/web/src/pages/ProjectDetailPage.tsx` | PC 桌面分支 L1375 渲染 `ExplorerFolderGrid`、L1386 渲染 `AssetWaterfallList`；compact 分支走 `AssetCardList`。 |
| `material-storage/web/src/pages/FolderDetailPage.tsx` | PC 桌面分支 L210 渲染 `AssetWaterfallList`；compact 或 `detail` 分支走 `AssetCardList`（L202–L208）。 |
| `material-storage/web/src/pages/SettingsPage.tsx` | `/ms-static/web/settings` 页面（路由见 `App.tsx:125`）。已引入 `useCompactViewport()`（L29, L42），区块复用 `BlockTitle`（L32–L38）与 `cardStyle` / `iconBoxStyle` / `titleStyle` / `descStyle`（L99–L117，卡片 `maxWidth: 640`）。现有三区块：「账号与安全」「偏好」「MCP / AI 接入」。 |
| `material-storage/web/src/lib/use-viewports.ts` | 视口判定唯一源 `useCompactViewport()`（`<1024px` 为 `true`）。硬性约定：消费组件所有 hooks 必须置顶无条件调用，禁止在 `compact` 条件分支内挂 hook。 |

### 2.2 全量调用方与影响面排查
经全仓检索 `material-storage/web/src/`：
- **`AssetWaterfallList` 全部调用方（2 处）**：`ProjectDetailPage.tsx:1386`、`FolderDetailPage.tsx:210`。
- **`AssetWaterfallItem` 全部调用方（1 处）**：`AssetWaterfallList.tsx:132`。
- **`ExplorerFolderGrid` 全部调用方（1 处）**：`ProjectDetailPage.tsx:1375`。
- **`SettingsPage` 全部调用方（1 处）**：`App.tsx:125`（`<Route path="/settings" element={<SettingsPage />} />`）。

### 2.3 项目既有规范与可复用基础设施
- **技术栈**：React `19.2.6`、TypeScript `~6.0.2`、Ant Design `6.4.2`（`InputNumber`、`Button`、`Space` 等开箱即用）、`lucide-react` `1.16.0`、Vite `8.0.12`、ESLint `10.3.0`。
- **本地存储惯例**：独立 key 常量 + `try/catch` 读写 + 严格白名单/范围校验兜底（见 `hooks/use-view-mode.ts`、`lib/desktopNotify.ts`、`api/client.ts`）。
- **设计令牌**：`styles/tokens.css` 已提供 `--ms-radius-sm`（6px）、`--ms-radius-md`（8px）、`--ms-surface`、`--ms-hairline`、`--ms-ink`、`--ms-ink-muted`、`--ms-accent`、`--ms-accent-soft` 等。
- **校验命令**：`cd material-storage/web && pnpm lint && pnpm build`（`build` 包含 `tsc -b && vite build`，产物输出到 `../api/app/static/web/`）。

---

## 3. 已确认的决策与前提假设

### 3.1 与用户确认的关键决策
1. **生效范围（D1）**：两处 PC 瀑布流页（项目详情页 + 独立文件夹页）均生效，且项目详情页上方的子文件夹卡片区（`ExplorerFolderGrid`）列数同步跟随配置变化。
   - *衍生影响说明*：`ExplorerFolderGrid` 在大图模式下此前写死 4 列，接入本配置后默认值为大图列数 `2` 列（与下方瀑布流对齐），修改大图列数时二者保持同步。
2. **大列数视觉适配（D2）**：按列数分三级密度自适应紧凑样式（`≤ 6` 列与现状完全一致；`7–12` 列紧凑；`13–20` 列高密），保障 10–20 列时瓦片与文件夹卡片不重叠、不破版。
3. **设置页交互与显隐（D3）**：
   - 修改数值即时落盘生效，并提供「恢复默认」按钮；
   - 小图 / 大图列数各自独立校验 `1–20` 整数，不做「小图 ≥ 大图」强制约束；
   - 移动端（`compact === true`）设置页隐藏「视图展示配置」区块，仅 PC 端可见。

### 3.2 前提假设
- 无需修改 `ProjectDetailPage.tsx` 与 `FolderDetailPage.tsx`：列数配置由 `AssetWaterfallList` 与 `ExplorerFolderGrid` 内部直接订阅同一 hook 获取，保持两页零侵入。
- React 19 内置 `useSyncExternalStore` 可直接使用，无需引入额外状态库或全局 Context Provider。

---

## 4. 总体设计方案

### 4.1 核心思路与取舍
- **新建单一配置模块 `hooks/use-view-grid-columns.ts`**：
  - 负责 `localStorage` key `ms-pc-view-grid-columns` 的读写、范围校验/清洗（`1–20` 整数）、默认值兜底（`{ small: 5, large: 2 }`）、密度档位派生函数 `getGridDensity(cols)`。
  - 基于 `useSyncExternalStore` + 模块级监听器集合 + `window` `storage` 事件实现状态订阅：
    - 相比「只在 `App.tsx` 加 Context」：零侵入 `App.tsx`，组件内聚；
    - 相比「普通 `useState` 各自读 `localStorage`」：既保证同页多组件（`ExplorerFolderGrid` + `AssetWaterfallList`）状态强一致，又自动支持**跨标签页实时生效**（A 标签改设置，B 标签的项目页立即重排，无需刷新）；
    - 模块级快照缓存确保 `getSnapshot()` 返回稳定引用，避免 React 19 无限重渲染；且在无痕模式 `localStorage` 写入抛异常时仍以内存态兜底生效。

### 4.2 数据流与状态流转

```mermaid
flowchart LR
  subgraph Settings["SettingsPage (/ms-static/web/settings, PC only)"]
    UI["InputNumber(小图 1-20 / 大图 1-20) + 恢复默认"]
  end

  subgraph Store["hooks/use-view-grid-columns.ts"]
    API["writeViewGridColumns() / resetViewGridColumns()"]
    MEM["模块级快照缓存 + listeners Set"]
    LS[("localStorage\nms-pc-view-grid-columns")]
    HOOK["useViewGridColumns()\n(useSyncExternalStore + storage event)"]
    DENSITY["getGridDensity(cols)\nnormal | compact | dense"]
  end

  subgraph Consumers["PC 视图消费者（无需改页面文件）"]
    WL["AssetWaterfallList\n(ProjectDetailPage + FolderDetailPage)"]
    WI["AssetWaterfallItem\n(接收 density prop)"]
    FG["ExplorerFolderGrid\n(ProjectDetailPage)"]
  end

  UI -- "合法整数即时写入 / 失焦钳制" --> API
  API -- "sanitize [1,20] + JSON.stringify" --> LS
  API -- "更新缓存并通知同标签订阅者" --> MEM
  LS -. "跨标签页 storage 事件" .-> HOOK
  MEM --> HOOK
  HOOK --> WL
  HOOK --> FG
  WL --> DENSITY
  DENSITY -- "gap + density" --> WI
  FG --> DENSITY
```

---

## 5. 详细改动清单

### 5.1 新增：`material-storage/web/src/hooks/use-view-grid-columns.ts`
- **改动目的**：集中管理 PC 视图列数配置的常量、类型、清洗校验、`localStorage` 持久化、跨组件/跨标签同步 hook 与密度档位计算。
- **导出类型与常量**：
  ```ts
  export interface ViewGridColumns {
    small: number; // 范围 1..20，默认 5
    large: number; // 范围 1..20，默认 2
  }

  export type GridDensity = 'normal' | 'compact' | 'dense';

  export const VIEW_GRID_COLUMNS_KEY = 'ms-pc-view-grid-columns';
  export const VIEW_GRID_COLS_MIN = 1;
  export const VIEW_GRID_COLS_MAX = 20;
  export const DEFAULT_VIEW_GRID_COLUMNS: Readonly<ViewGridColumns> = {
    small: 5,
    large: 2,
  };
  ```
- **导出函数与核心逻辑**：
  1. `clampGridCols(value: unknown, fallback: number): number`
     - 若 `typeof value !== 'number' || !Number.isFinite(value)`，返回 `fallback`；
     - 否则返回 `Math.min(VIEW_GRID_COLS_MAX, Math.max(VIEW_GRID_COLS_MIN, Math.round(value)))`。
  2. `getGridDensity(cols: number): GridDensity`
     - `cols <= 6` → `'normal'`
     - `cols <= 12` → `'compact'`
     - 其余（`13–20`）→ `'dense'`
  3. `readViewGridColumns(): ViewGridColumns`
     - `try` 读取 `localStorage.getItem(VIEW_GRID_COLUMNS_KEY)`；
     - 若无值或 `JSON.parse` 失败或解析结果非普通对象 → 返回 `DEFAULT_VIEW_GRID_COLUMNS`；
     - 分别对 `parsed.small`（fallback `5`）与 `parsed.large`（fallback `2`）调用 `clampGridCols`。
  4. `writeViewGridColumns(patch: Partial<ViewGridColumns>): ViewGridColumns`
     - 以当前快照为底合并 `patch`，逐字段 `clampGridCols`；
     - 若合并结果与当前缓存 `small` 和 `large` 均相等，直接返回（避免无效写入与重渲染）；
     - 更新模块级快照缓存 `snapshot = next`；
     - `try { localStorage.setItem(VIEW_GRID_COLUMNS_KEY, JSON.stringify(next)); } catch { /* ignore */ }`；
     - 遍历通知模块内 `listeners` 集合。
  5. `resetViewGridColumns(): ViewGridColumns`
     - 调用 `writeViewGridColumns(DEFAULT_VIEW_GRID_COLUMNS)`（也可直接写入默认 JSON，确保同标签与跨标签同步收到更新）。
  6. `useViewGridColumns(): readonly [ViewGridColumns, (patch: Partial<ViewGridColumns>) => void, () => void]`
     - 使用 `useSyncExternalStore(subscribe, getSnapshot)`；
     - `subscribe(listener)`：将 `listener` 加入模块级 `Set`，并注册 `window.addEventListener('storage', onStorage)`（仅当 `e.key === VIEW_GRID_COLUMNS_KEY || e.key === null` 时重读并刷新快照缓存，触发 `listener`）；返回清理函数移除 `listener` 与 `storage` 监听；
     - 返回 `[cols, writeViewGridColumns, resetViewGridColumns] as const`。
  - **关键实现细节（防无限循环）**：`getSnapshot()` 仅在首次初始化或缓存失效时调用 `readViewGridColumns()`，若读取到的 `small/large` 与现有 `snapshot` 一致，则复用旧对象引用，确保 `Object.is` 稳定。

---

### 5.2 修改：`material-storage/web/src/components/AssetWaterfallList.tsx`
- **改动目的**：将硬编码的 `5 / 2` 列替换为 `useViewGridColumns()` 读取值，并按 `getGridDensity(cols)` 调整网格间距与向子瓦片透传 `density`。
- **具体变更点**：
  1. 顶部 import `useViewGridColumns`, `getGridDensity`, `GridDensity`（来自 `../hooks/use-view-grid-columns`）。
  2. 在组件函数体最顶部（`useMemo` 及所有 `if (...) return` 之前）调用：
     ```ts
     const [gridCols] = useViewGridColumns();
     const cols = variant === 'small' ? gridCols.small : gridCols.large;
     const density = getGridDensity(cols);
     const gap = density === 'normal' ? 12 : density === 'compact' ? 8 : 6;
     ```
  3. 更新 loading 占位分支（L79–L112）：外层 grid 与每列 flex 的 `gap` 均使用上述 `gap` 变量；`borderRadius` 在 `dense` 下为 `'var(--ms-radius-sm)'`，其余保持 `'var(--ms-radius-md)'`；列数自动跟随 `cols`（每列 `rows = 2` 个骨架）。
  4. 更新正文渲染分支（L121–L148）：外层 grid 与每列 flex 的 `gap` 均使用上述 `gap` 变量；向 `<AssetWaterfallItem>` 传入 `density={density}`。
  5. 更新文件头注释，去掉「小图 5 列 / 大图 2 列」写死描述，注明默认值与本地配置来源。

---

### 5.3 修改：`material-storage/web/src/components/AssetWaterfallItem.tsx`
- **改动目的**：接收可选 `density?: GridDensity` prop，在 `compact` / `dense` 档位下微缩图标、角标、内边距与字号；`normal` 档位保持与现状逐像素一致。
- **Props 变更**：
  ```ts
  /** 列数密度档位（由 AssetWaterfallList 按列数派生；默认 'normal' 与现状像素一致） */
  density?: GridDensity;
  ```
- **三档视觉参数映射表**（在组件内定义为纯函数或只读配置）：

  | 视觉元素 | `normal`（`≤6` 列，保持现状） | `compact`（`7–12` 列） | `dense`（`13–20` 列） |
  | --- | --- | --- | --- |
  | 容器 `borderRadius` | `var(--ms-radius-md)` | `var(--ms-radius-md)` | `var(--ms-radius-sm)` |
  | 兜底 `FileText` 尺寸 | `large ? 48 : 32` | `24` | `18` |
  | 选中对勾徽标 | `22×22`，`top/left: 8`，`Check 14` | `18×18`，`top/left: 5`，`Check 11` | `15×15`，`top/left: 3`，`Check 10` |
  | 媒体角标容器 | `large ? 26 : 22`，`left/bottom: 8` | `18×18`，`left/bottom: 5` | `15×15`，`left/bottom: 3` |
  | 媒体角标图标 | Live `15/13` / Play `12/10` | Live `11` / Play `9` | Live `9` / Play `8` |
  | hover 文件名浮层 | `padding: 22px 10px 8px`，`fontSize: 12.5` | `padding: 14px 6px 5px`，`fontSize: 11` | `padding: 10px 4px 3px`，`fontSize: 10` |

- **不变项**：缩略图 `queryKey`（仍按 `variant` 请求 `size=small|large`，保留缓存互通）、`data-asset-id`、点击/双击/右键/键盘交互、选中描边与深链高亮逻辑全部不动。

---

### 5.4 修改：`material-storage/web/src/components/ExplorerFolderGrid.tsx`
- **改动目的**：文件夹卡片网格列数同步跟随 `useViewGridColumns()`（小图用 `gridCols.small`，大图用 `gridCols.large`），并按 `getGridDensity(cols)` 做大列数布局自适应。
- **具体变更点**：
  1. **Hooks 顺序红线**：在 `ExplorerFolderGrid` 函数体最顶部（**必须位于 `if (folders.length === 0) return null;` 之前**）调用：
     ```ts
     const [gridCols] = useViewGridColumns();
     if (folders.length === 0) return null;
     const cols = mode === 'small' ? gridCols.small : gridCols.large;
     const density = getGridDensity(cols);
     const gap = density === 'normal' ? 12 : density === 'compact' ? 8 : 6;
     ```
  2. 网格容器（L54–L58）的 `gridTemplateColumns` 使用 `repeat(${cols}, minmax(0, 1fr))`，`gap` 使用 `gap`。
  3. 向内部 `FolderCard` 传入 `density`：
     - **`normal`（`≤6` 列）**：保持现状横向布局（`padding: large ? '16px 16px' : '10px 12px'`、`gap: large ? 14 : 10`、`FolderIcon size={large ? 36 : 26}`、对勾 `20×20` 位于 `top/left: 8`、完整名称 + 文件项数 + 敏感标识）。
     - **`compact`（`7–12` 列）**：切为居中竖排（`flexDirection: 'column', alignItems: 'center', textAlign: 'center'`），`padding: '8px 6px'`，`gap: 4`，`FolderIcon size={22}`，对勾 `16×16` 位于 `top/left: 4`（`Check size={10}`），文件夹名 `fontSize: 11.5`、`width: '100%'` 单行省略，次级信息（项数/敏感）`fontSize: 10.5`、`justifyContent: 'center'`。
     - **`dense`（`13–20` 列）**：极致紧凑竖排，`padding: '6px 4px'`，`gap: 3`，`borderRadius: 'var(--ms-radius-sm)'`，`FolderIcon size={18}`，对勾 `14×14` 位于 `top/left: 3`（`Check size={9}`），文件夹名 `fontSize: 11`、`width: '100%'` 单行省略；隐藏次级文字行（项数/敏感字样，保留左侧 3px 敏感色条与原生 `title` 悬停提示全名），避免文字截断成不可读碎点。

---

### 5.5 修改：`material-storage/web/src/pages/SettingsPage.tsx`
- **改动目的**：在设置页新增「**视图展示配置**」区块（仅 PC 端 `!compact` 时渲染），让用户配置小图与大图模式的每行数量（`1–20`）并支持恢复默认。
- **区块位置**：置于「偏好」区块之后、「MCP / AI 接入」区块之前。
- **Hooks 与状态（全部置顶无条件调用，严守 `useCompactViewport` 约定）**：
  ```ts
  const [gridCols, updateGridCols, resetGridCols] = useViewGridColumns();
  const [smallDraft, setSmallDraft] = useState<number | null>(gridCols.small);
  const [largeDraft, setLargeDraft] = useState<number | null>(gridCols.large);

  // 外部变化（跨标签页 storage 同步 / 重置）时同步输入框草稿值
  useEffect(() => {
    setSmallDraft(gridCols.small);
    setLargeDraft(gridCols.large);
  }, [gridCols.small, gridCols.large]);
  ```
- **输入校验与实时落盘逻辑**：
  ```ts
  const handleColChange = (field: 'small' | 'large', val: number | null) => {
    if (field === 'small') setSmallDraft(val);
    else setLargeDraft(val);
    // 合法整数（1-20）立即持久化；清空或输入中途暂不打断用户键盘输入
    if (typeof val === 'number' && Number.isInteger(val)
        && val >= VIEW_GRID_COLS_MIN && val <= VIEW_GRID_COLS_MAX) {
      updateGridCols({ [field]: val });
    }
  };

  const handleColCommit = (field: 'small' | 'large') => {
    const draft = field === 'small' ? smallDraft : largeDraft;
    const current = gridCols[field];
    if (draft === null || !Number.isFinite(draft)) {
      // 清空后失焦 → 回退到当前已保存值
      if (field === 'small') setSmallDraft(current);
      else setLargeDraft(current);
      return;
    }
    const clamped = clampGridCols(draft, current);
    if (field === 'small') setSmallDraft(clamped);
    else setLargeDraft(clamped);
    updateGridCols({ [field]: clamped });
  };
  ```
- **UI 结构（沿用 `SettingsPage` 既有 `BlockTitle` + `cardStyle` + `maxWidth: 640` 视觉规范）**：
  - 仅在 `{!compact && (...)}` 内渲染 `<section style={{ marginBottom: 'var(--ms-sp-lg)' }}>`；
  - 标题行：`<BlockTitle>视图展示配置</BlockTitle>`；
  - 卡片主体（`maxWidth: 640`，复刻现有白底描边圆角卡片）：
    - 顶部说明行：左侧 `LayoutGrid` 图标盒（沿用 `iconBoxStyle`）+ 标题「每行展示数量」+ 说明「自定义 PC 端小图、大图模式下每行展示的图片与文件夹数量（1–20），仅保存在当前浏览器本地，实时生效。」+ 右侧「恢复默认」按钮（`size="small"`，`disabled={isDefault}`，点击调用 `resetGridCols()` 并 `message.success('已恢复默认视图配置')`）；
    - 下方两行配置项（或左右两列紧凑排布，含顶部 `1px solid var(--ms-hairline-soft)` 分隔线）：
      - **小图模式每行数量**：`<InputNumber min={1} max={20} precision={0} step={1} changeOnWheel={false} value={smallDraft} onChange={(v) => handleColChange('small', v)} onBlur={() => handleColCommit('small')} onPressEnter={() => handleColCommit('small')} suffix="张" />`（默认值提示：`默认 5`）；
      - **大图模式每行数量**：同上（绑定 `largeDraft` / `'large'`，默认值提示：`默认 2`）。
    - 注意：`antd` v6 `InputNumber` 的 `changeOnWheel={false}` 可防止用户在页面上下滚轮时误改数值；`precision={0}` 阻止小数点输入；`onChange` 泛型参数类型在 antd v6 中为 `number | null`（无需强转）。

---

## 6. 边界条件、异常处理与防新 Bug 设计

### 6.1 重点防 Bug 提示

> [!IMPORTANT]
> 实施前必读以下两条高危注意点：
> 1. **Hooks 顺序红线**：`ExplorerFolderGrid.tsx` 原第 38 行有 `if (folders.length === 0) return null;` 早退，接入 `useViewGridColumns()` **必须置于该判断之前**，防止切换有/无子文件夹目录时触发 React Hooks 数量不一致崩溃；`SettingsPage.tsx` 所有 hooks（`useViewGridColumns`、`useState`、`useEffect`）同样必须置顶无条件调用，严禁放进 `!compact` 分支内。
> 2. **默认行为变更说明**：按已确认决策（D1：文件夹卡片列数也跟随变化），`ExplorerFolderGrid` 在大图模式下默认将由原先写死的 `4` 列变为跟随大图默认值的 `2` 列（与下方瀑布流对齐），属预期行为而非回归 Bug。

### 6.2 防新 Bug 自检对照表

对照防新 Bug 自检表逐项落实：

| 检查维度 | 风险点 | 本方案兜底措施 |
| --- | --- | --- |
| **调用方全覆盖** | 遗漏复用瀑布流或文件夹网格的页面 | 已全仓检索确认：`AssetWaterfallList` 仅 2 处（`ProjectDetailPage`、`FolderDetailPage`），`ExplorerFolderGrid` 仅 1 处（`ProjectDetailPage`），均直接内部消费 `useViewGridColumns`，无遗漏。 |
| **状态与数据一致** | 同页文件夹网格与瀑布流列数不同步；双标签页一边改设置另一边未刷新；`useSyncExternalStore` 快照每次新建对象导致无限渲染 | 模块级 `snapshot` 缓存保证引用稳定；写入同步触发同标签 `listeners`；监听 `window` `storage` 事件实现跨标签即时同步。 |
| **边界与异常输入** | ① 输入 `0` / 负数 / `>20` / 小数 / 非数字 / 清空失焦；② 手工篡改 `localStorage` 为非法 JSON / 数组 / 缺字段；③ 隐私模式 `localStorage` 不可用抛错；④ 资产数或文件夹数少于设定列数（如 1 项配 20 列）；⑤ 滚轮误触 `InputNumber` | ① `handleColChange` + `handleColCommit` 钳制 `[1, 20]` 整数、空值回退上次有效值；② `readViewGridColumns` + `clampGridCols` 逐字段清洗并回落默认值；③ `try/catch` 兜底，写入失败仍更新内存快照供当前会话生效；④ CSS Grid 与贪心分桶对空列天然安全（空列高度 0，不报错）；⑤ `InputNumber` 显式设 `changeOnWheel={false}`。 |
| **老数据与向后兼容** | 老用户无新 key；旧 key `ms-pc-folder-view-mode` 受干扰 | 使用独立新 key `ms-pc-view-grid-columns`，完全不触碰旧 key；无缓存时默认 `{ small: 5, large: 2 }`。 |
| **生命周期与资源** | ① `ExplorerFolderGrid.tsx:38` 原有 `if (folders.length === 0) return null;` 在 hook 前导致切目录崩页；② `SettingsPage` 在 `compact` 分支内调用 hook 导致桌面首挂载崩页；③ `storage` 事件监听器泄漏 | ① 强制 `useViewGridColumns()` 置于 `ExplorerFolderGrid` 第一行（早退之前）；② `SettingsPage` 所有 hook 置顶无条件调用，仅 JSX 用 `{!compact && ...}`；③ `subscribe` 返回的 cleanup 准确 `removeEventListener` 并从 `Set` 删除 listener。 |
| **存量路径防回归** | 默认值下样式漂移；详情模式/移动端被波及；深链定位/多选/右键/格式角标失效 | 默认 `5 / 2` 均走 `normal` 档，瀑布流样式逐像素不变；详情模式与移动端完全不经过本次改动组件；`AssetWaterfallItem` 的 `data-asset-id`、点击/双击/右键/键盘及缩略图 `queryKey` 零改动。 |

---

## 7. 分步实施计划

- **Step 1：新增 `material-storage/web/src/hooks/use-view-grid-columns.ts`**
  - 前置依赖：无。
  - 改动内容：实现常量、类型、`clampGridCols`、`getGridDensity`、`readViewGridColumns`、`writeViewGridColumns`、`resetViewGridColumns` 与 `useViewGridColumns`。
  - 本步自检：TypeScript 无报错，逻辑覆盖非法 JSON、越界值、隐私模式异常及 `getSnapshot` 引用稳定。

- **Step 2：改造 `AssetWaterfallItem.tsx`、`AssetWaterfallList.tsx` 与 `ExplorerFolderGrid.tsx`**
  - 前置依赖：Step 1。
  - 改动内容：
    - `AssetWaterfallItem` 增加 `density?: GridDensity` 三档样式适配；
    - `AssetWaterfallList` 接入 `useViewGridColumns()` 与 `getGridDensity(cols)`，同步更新 loading 骨架与正文网格；
    - `ExplorerFolderGrid` 在早退之前接入 `useViewGridColumns()`，接入 `getGridDensity(cols)` 及 `FolderCard` 三档布局适配。
  - 本步自检：核对 `ExplorerFolderGrid` hooks 位于 `if (folders.length === 0) return null;` 之前；确认默认 `5 / 2` 落在 `normal` 档。

- **Step 3：在 `SettingsPage.tsx` 接入「视图展示配置」区块**
  - 前置依赖：Step 1。
  - 改动内容：顶部无条件调用 `useViewGridColumns()` 与草稿态 `useState`/`useEffect`；在 `{!compact && ...}` 下渲染「视图展示配置」卡片（小图/大图 `InputNumber` 1–20 +「恢复默认」按钮）。
  - 本步自检：确认 `compact` 视口不渲染该区块且无 hooks 警告；`InputNumber` 支持键盘直输两位数、清空回退、越界钳制、禁用滚轮误改。

- **Step 4：静态检查与构建验证**
  - 前置依赖：Step 1–3。
  - 改动内容：在 `material-storage/web` 运行 `pnpm lint` 与 `pnpm build`，确认 ESLint 零告警、TypeScript 编译与 Vite 打包通过。

---

## 8. 测试与验收方案

### 8.1 新增功能测试用例

| 编号 | 场景 | 操作步骤 | 预期结果 |
| --- | --- | --- | --- |
| TC-01 | 默认值首次访问 | 清空 `localStorage` 中 `ms-pc-view-grid-columns`，PC 端打开 `/ms-static/web/settings` | 显示「视图展示配置」区块：小图 `5`、大图 `2`，「恢复默认」按钮禁用；项目详情页小图 5 列、大图 2 列（含上方文件夹网格）。 |
| TC-02 | 修改并实时落盘 | 在 `/settings` 将小图改为 `8`、大图改为 `4`（不点任何保存按钮），刷新 `/settings` | `localStorage['ms-pc-view-grid-columns']` 为 `{"small":8,"large":4}`；刷新后仍显示 `8` 和 `4`，「恢复默认」按钮可点。 |
| TC-03 | 两页 + 文件夹网格生效 | 保持小图 `8`、大图 `4`，分别进入项目详情页（含子文件夹与文件）和独立文件夹页 `/folders/:id`，切换小图 / 大图 | 两页瀑布流均为小图 8 列 / 大图 4 列；项目详情页子文件夹网格同步为小图 8 列 / 大图 4 列。 |
| TC-04 | 边界值 `1` 与 `20` | 将小图设为 `20`、大图设为 `1`，进入项目详情页分别切小图与大图 | 小图 20 列以 `dense` 紧凑模式展示（`gap: 6px`，图标/对勾/角标缩小无严重重叠，文件夹卡片竖排紧凑）；大图 1 列满宽正常展示。 |
| TC-05 | 独立数值关系 | 将小图设为 `3`、大图设为 `10`（小图 < 大图） | 正常保存并按 `3` 和 `10` 生效，不被拦截。 |
| TC-06 | 非法输入与越界钳制 | 在输入框分别键入 `0`、`-5`、`99`、`3.7`、清空后失焦 | `0`/`-5` 失焦钳制为 `1`；`99` 失焦钳制为 `20`；小数自动取整；清空后失焦恢复上一次有效值；滚轮滚动不误改数值。 |
| TC-07 | 恢复默认 | 点击「恢复默认」按钮 | 小图回到 `5`、大图回到 `2`，弹提示「已恢复默认视图配置」，按钮重新禁用，`localStorage` 同步更新。 |
| TC-08 | 跨标签页同步 | 标签 A 打开项目详情页（小图模式），标签 B 打开 `/settings` 修改小图列数为 `6` | 切回标签 A 无需刷新，瀑布流与文件夹网格已自动变为 6 列。 |
| TC-09 | 缓存脏数据兜底 | DevTools 手动将 `ms-pc-view-grid-columns` 改为 `"{bad"`、`{"small":999,"large":"abc"}`、`null`，刷新页面 | 页面不报错白屏：非法 JSON 回落 `5 / 2`；部分合法时逐字段清洗（如 `20 / 2`）。 |
| TC-10 | 移动端隐藏 | 将视口调至 `<1024px`（compact），打开 `/settings` | 「视图展示配置」区块不渲染，其余「账号与安全」「偏好」「MCP / AI 接入」正常显示且控制台无 React Hooks 报错。 |

### 8.2 存量功能回归检查清单
- **项目详情页详情模式**：切换至「详情」模式，表格列、排序、多选、右键菜单、双选集与批量操作均与改动前一致。
- **有/无子文件夹切换**：在项目详情页从「含子文件夹的目录」切换到「无子文件夹的纯文件目录」再切回，确认 `ExplorerFolderGrid` 不触发 Hooks 异常。
- **瀑布流交互**：单击多选（项目页）/ 单击开详情抽屉（文件夹页）、双击预览、右键菜单、键盘 Enter/Space、盲搜 `?asset=` 深链定位高亮、livp/video 左下角格式角标均正常。
- **移动端列表**：`<1024px` 视口下项目详情页与文件夹页仍为 `AssetCardList`，零变化。

### 8.3 自动化校验命令
```powershell
cd e:\qbb\github_not_me\rushes-lab\material-storage\web
pnpm lint
pnpm build
```

---

## 9. 风险评估与回滚方案

### 9.1 风险与缓解
- **风险 1（低）**：用户将 `ExplorerFolderGrid` 所在目录的大图模式列数保持默认 `2` 时，文件夹卡片由原来的 4 列变为 2 列（更宽）。
  - *缓解*：符合用户明确确认的「文件夹卡片列数也跟随变化」诉求；横向卡片宽度拉大后长文件夹名可读性反而更好，无布局异常。
- **风险 2（低）**：在窄 PC 窗口（如 `1024px` 宽 + 左侧文件夹树展开）下设置 20 列，单列物理宽度仅约 `28–35px`，极端情况下缩略图仍会非常小。
  - *缓解*：已通过 `dense` 档收窄 `gap: 6px`、微缩图标与角标并保留原生 `title` 悬停文件名和点击/双击交互，确保不溢出不重叠；且用户可随时在设置页一键「恢复默认」。

### 9.2 回滚方案
本改动为纯前端增量、无数据库迁移、无后端接口变更，回滚极简：
1. `git revert <commit>` 回退前端 5 个文件变更（1 新增 + 4 修改）；
2. 重新执行 `pnpm build` 并发布前端静态产物；
3. 浏览器中残留的 `localStorage['ms-pc-view-grid-columns']` 为孤立键值对，旧代码不读取，零副作用。
