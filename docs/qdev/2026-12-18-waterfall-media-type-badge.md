# 小图/大图瀑布流视图新增 LIVP 实况与视频左下角格式角标方案

- 日期：2026-12-18
- 状态：待评审 / 待实施
- 涉及范围：`material-storage/web/`（仅前端展示层，无后端 / 数据库 / 接口变更）

---

## 1. 背景与目标

### 1.1 需求背景
PC 项目详情页重构为网盘式三视图（详情 / 小图 / 大图）后，小图（5 列）与大图（2 列）瀑布流模式直接渲染资产封面缩略图，默认不展示文件名与扩展名（仅鼠标悬停时底部浮出文件名）。由于 `.livp`（实况照片）和视频文件在后端都会生成静态缩略图，肉眼浏览时与普通静态图片完全无异，查看者无法快速区分哪些素材是实况照片、哪些是视频。

### 1.2 目标清单
1. 在小图（`small`）与大图（`large`）瀑布流模式下，为 `.livp` 文件瓦片左下角展示 **【实况】纯图标胶囊角标**（经典 Live Photo 同心虚线圆图标）。
2. 为视频格式文件瓦片左下角展示 **【播放】纯图标胶囊角标**（实心播放三角图标）。
3. 其他格式（普通图片、HEIC、PDF、文档、未知格式等）不做任何处理，保持现状。
4. 鼠标悬停在瓦片上展示底部文件名浮层时，左下角角标自动隐藏，不遮挡文件名开头。
5. 角标在纯白、纯黑及复杂背景缩略图上均有清晰对比度，且不阻断单击选中/打开、双击预览、右键菜单和键盘交互。

### 1.3 非目标（明确不做）
- 不修改 PC「详情」表格视图（`ExplorerDetailTable.tsx`，该视图已直接展示完整文件名与扩展名）。
- 不修改移动端（compact `<1024px`）卡片列表（`AssetCardList.tsx`）及 32×32 小缩略图组件（`AssetThumbnail.tsx`）。
- 不修改后端接口、数据库 Schema、缩略图生成管线或移动端 App。
- 不在角标上增加点击直播功能（仍沿用既有的单击勾选/打开、双击预览交互）。

---

## 2. 现状调研与代码依据

### 2.1 主链路与既有架构
| 模块 | 文件路径与行号 | 现状说明 |
| --- | --- | --- |
| 瀑布流单瓦片 | `material-storage/web/src/components/AssetWaterfallItem.tsx:42-188` | 小图（`variant='small'`）与大图（`variant='large'`）共用同一瓦片组件。根节点为 `position: relative` 的 `div[role="button"]`，内部已有：封面图 / `FileText` 兜底（`:126-149`）、左上角 `selected` 选中对勾徽标（`:151-161`，`top: 8, left: 8, zIndex: 2`）、底部 `hover` 文件名浮层（`:163-185`，`left: 0, right: 0, bottom: 0, zIndex: 1`）。 |
| 瀑布流容器 | `material-storage/web/src/components/AssetWaterfallList.tsx:57-150` | 按 `variant` 切 5 列 / 2 列，贪心最短列分配并逐项渲染 `<AssetWaterfallItem />`（`:132-144`）。 |
| 资产类型定义 | `material-storage/web/src/api/types.ts:362-387` | `Asset` 包含 `filename: string`、`content_type: string \| null`、`tags?: { thumbnail_key?: string; ... }`，前端已有判定所需全部字段，无需后端加字段。 |
| 现有 LIVP 判定 | `material-storage/web/src/lib/asset-download.ts:50-53` | 已导出共享工具函数 `isLivpAsset(a: Asset): boolean`（`a.filename.toLowerCase().endsWith('.livp')`）。 |
| 后端视频/LIVP 判定基准 | `material-storage/api/app/services/thumb_exts.py:13-43` | 后端单一事实源：`VIDEO_EXTS` 含 12 个扩展名（`.mp4`, `.mov`, `.webm`, `.m4v`, `.avi`, `.mkv`, `.3gp`, `.mts`, `.m2ts`, `.wmv`, `.mpg`, `.mpeg`，刻意排除 `.ts`）；判定口径为 `content_type` 以 `video/` 开头 OR 扩展名命中 `VIDEO_EXTS`；且 `upload_stats.py:93` 明确 `.livp` 优先级高于 `video/*`。 |
| 现有设计令牌 | `material-storage/web/src/styles/tokens.css:21-89` | 暖中性纸面风格，`--ms-ink: #1A1A1A`、`--ms-surface: #FFFFFF`；遮罩色在 `AssetWaterfallItem.tsx:174` 采用 `rgba(26, 26, 26, ...)`（与 `--ms-ink` 同色系）。 |
| 图标库 | `material-storage/web/package.json:27` | 已安装 `lucide-react@^1.16.0`（已有 `Play` 图标，见 `PreviewLivp.tsx:8`、`BaiduNewTaskModal.tsx:11`）。 |

### 2.2 全量调用方与影响面排查
经全仓检索 `AssetWaterfallList` / `AssetWaterfallItem`，当前仅有两处页面调用：
1. `material-storage/web/src/pages/ProjectDetailPage.tsx:1386-1397`（PC 项目详情页小图/大图视图）
2. `material-storage/web/src/pages/FolderDetailPage.tsx:210-217`（独立文件夹页 `/folders/:folderId` PC 小图/大图视图）

无其他组件直接引用 `AssetWaterfallItem`。直接改在 `AssetWaterfallItem` 内可零改动 props 契约，两处页面自动同步生效。

---

## 3. 已确认的决策与前提假设

### 3.1 与用户确认的关键决策
| 决策项 | 确认结论 | 理由 |
| --- | --- | --- |
| D1 · 角标视觉形态 | **纯图标深色半透明胶囊**：livp 使用经典实况同心虚线圆图标，视频使用实心播放三角图标 | 轻巧不遮挡缩略图主体，5 列小图下依然干净不拥挤，且两种图标具有通用视觉直觉。 |
| D2 · Hover 重叠处理 | **悬停时隐藏左下角角标**（`!hover` 时显示） | 悬停时底部浮层已显示含扩展名的完整 `asset.filename`，隐藏角标可避免遮挡文件名开头，视觉零冲突。 |
| D3 · 生效页面范围 | **项目详情页与独立文件夹页同步生效** | 统一改在共享组件 `AssetWaterfallItem` 内，保持全站 PC 瀑布流视觉与认知一致，改动面最小。 |

### 3.2 前提假设
- 后端返回的 `Asset` 列表已包含 `filename` 与 `content_type`（现状已满足，`types.ts:365,371`）。
- 仅依据前端现有 `filename` 扩展名与 `content_type` 即可准确识别 `.livp` 与视频文件，不依赖额外异步接口（如 `live-preview-url`）。

---

## 4. 总体设计方案

### 4.1 核心设计思路
1. **单一收敛改动**：全部逻辑收敛在 `AssetWaterfallItem.tsx` 内（复用已有 `isLivpAsset`），不改动 `AssetWaterfallList` 及两个页面调用方，不新增 props、不新增状态、不新增网络请求。
2. **媒体类型判定对齐后端真源**：
   - 在 `AssetWaterfallItem.tsx` 内定义与后端 `thumb_exts.py:13-16` 一致的 `VIDEO_EXTS`（12 个扩展名，刻意不含 `.ts`），通过纯函数 `getMediaBadgeKind(asset: Asset): 'livp' | 'video' | null` 判定：
     - 优先判 `isLivpAsset(asset)` → `'livp'`（防止异常 `video/*` MIME 抢判 `.livp`）。
     - 次判 `content_type` 以 `video/` 开头（大小写不敏感）或扩展名命中 `VIDEO_EXTS` → `'video'`。
     - 其余返回 `null`（不渲染角标）。
   - 相比 `AssetPreviewModal.tsx:47` 的 4 个浏览器直播视频扩展名，对齐后端 12 个视频扩展名可覆盖 `.avi`/`.mkv`/`.wmv` 等后端已生成视频封面的素材，避免“有视频封面却没播放角标”的漏标问题。
3. **视觉与尺寸设计**：
   - 定位：`position: 'absolute'`, `left: 8`, `bottom: 8`, `zIndex: 1`, `pointerEvents: 'none'`。
   - 显隐条件：`badgeKind !== null && !hover`（平时常驻左下角，hover 展示文件名时隐去）。
   - 外观：圆形深色磨砂胶囊，兼顾纯白/纯黑画面对比度：
     - 背景：`rgba(26, 26, 26, 0.62)`
     - 描边：`1px solid rgba(255, 255, 255, 0.22)`
     - 模糊：`backdropFilter: 'blur(4px)'`（不支持的浏览器自动回退为纯半透明底）
     - 前景色：`#FFFFFF`
   - 尺寸随 `variant` 适配：
     - `small`（5 列）：容器 `22px × 22px`（与左上角选中对勾 22px 视觉平衡），图标 `13px`（livp）/ `11px`（视频实心三角，`marginLeft: 1` 视觉居中）。
     - `large`（2 列）：容器 `26px × 26px`，图标 `15px`（livp）/ `13px`（视频实心三角，`marginLeft: 1`）。
   - 图标选型：
     - **livp 实况图标**：轻量内联 `<LivePhotoIcon size={...} />` SVG（`viewBox="0 0 24 24"`），绘制经典 Live Photo 三层同心元素——外圈虚线圆（`r="9.5"`, `strokeDasharray="2.2 2.2"`）+ 内圈实线圆（`r="5.5"`）+ 中心实心圆点（`r="1.8"`），`stroke="currentColor"`，零外部依赖。
     - **视频播放图标**：直接复用 `lucide-react` 的 `<Play size={...} fill="currentColor" strokeWidth={1.8} />`。

### 4.2 渲染决策流
```mermaid
flowchart LR
    A[AssetWaterfallItem 渲染] --> B{getMediaBadgeKind}
    B -->|".livp 后缀"| C["badgeKind = 'livp'"]
    B -->|"video/* 或 VIDEO_EXTS"| D["badgeKind = 'video'"]
    B -->|其他格式| E["badgeKind = null（不渲染）"]
    C --> F{hover?}
    D --> F
    F -->|false| G["左下角渲染纯图标胶囊 (pointerEvents: none)"]
    F -->|true| H["隐藏角标，底部展示文件名浮层"]
```

---

## 5. 详细改动清单

### 5.1 修改：`material-storage/web/src/components/AssetWaterfallItem.tsx`

- **改动目的**：在瓦片左下角增加 `.livp`（实况）与视频（播放）纯图标角标，悬停时自动隐藏。
- **接口 / Props 变更**：无（`Props` 接口保持完全不变）。
- **新增导入**：
  - 从 `lucide-react` 追加导入 `Play`（现为 `import { FileText, Check } from 'lucide-react';` → 改为 `import { FileText, Check, Play } from 'lucide-react';`）。
  - 导入 `isLivpAsset`：`import { isLivpAsset } from '../lib/asset-download';`。
- **新增模块内部符号（不 export，避免触发 `react-refresh/only-export-components`）**：
  1. `type MediaBadgeKind = 'livp' | 'video';`
  2. `const VIDEO_EXTS = new Set(['.mp4', '.mov', '.webm', '.m4v', '.avi', '.mkv', '.3gp', '.mts', '.m2ts', '.wmv', '.mpg', '.mpeg']);`
     （注释标明与后端 `api/app/services/thumb_exts.py` 保持同口径、刻意排除 `.ts`。）
  3. `function getMediaBadgeKind(asset: Asset): MediaBadgeKind | null`：
     ```ts
     function getMediaBadgeKind(asset: Asset): MediaBadgeKind | null {
       // 1. 优先判定 livp（防止异常 video/* content_type 误归为视频）
       if (isLivpAsset(asset)) return 'livp';
       // 2. content_type video/* 前缀（大小写不敏感）
       const ct = (asset.content_type ?? '').toLowerCase();
       if (ct.startsWith('video/')) return 'video';
       // 3. 扩展名兜底（覆盖 Firefox 等上传落 application/octet-stream 的场景）
       const name = (asset.filename ?? '').toLowerCase();
       const dot = name.lastIndexOf('.');
       if (dot >= 0 && VIDEO_EXTS.has(name.slice(dot))) return 'video';
       return null;
     }
     ```
  4. `function LivePhotoIcon({ size }: { size: number })`：
     ```tsx
     function LivePhotoIcon({ size }: { size: number }) {
       return (
         <svg
           width={size}
           height={size}
           viewBox="0 0 24 24"
           fill="none"
           stroke="currentColor"
           strokeWidth="1.9"
           strokeLinecap="round"
           aria-hidden="true"
         >
           {/* 外圈虚线圆 */}
           <circle cx="12" cy="12" r="9.5" strokeDasharray="2.2 2.4" />
           {/* 内圈实线圆 */}
           <circle cx="12" cy="12" r="5.2" />
           {/* 中心实心点 */}
           <circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none" />
         </svg>
       );
     }
     ```
- **组件内渲染变更**（位于 `AssetWaterfallItem` 返回 JSX 中，`selected` 徽标与 `hover` 浮层之间）：
  - 计算 `const badgeKind = getMediaBadgeKind(asset);`
  - 根据 `variant` 取尺寸：`const badgeBoxSize = variant === 'large' ? 26 : 22;`
  - 渲染条件：`{badgeKind && !hover && ( ... )}`：
    ```tsx
    {badgeKind && !hover && (
      <span
        aria-hidden="true"
        style={{
          position: 'absolute',
          left: 8,
          bottom: 8,
          zIndex: 1,
          width: badgeBoxSize,
          height: badgeBoxSize,
          borderRadius: '50%',
          background: 'rgba(26, 26, 26, 0.62)',
          border: '1px solid rgba(255, 255, 255, 0.22)',
          backdropFilter: 'blur(4px)',
          color: '#FFFFFF',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          pointerEvents: 'none',
        }}
      >
        {badgeKind === 'livp' ? (
          <LivePhotoIcon size={variant === 'large' ? 15 : 13} />
        ) : (
          <Play
            size={variant === 'large' ? 12 : 10}
            fill="currentColor"
            strokeWidth={1.8}
            style={{ marginLeft: 1 }}
          />
        )}
      </span>
    )}
    ```

### 5.2 变更记录（实施落地时同步更新）
- 按 `AGENTS.md` 约定，在功能实施并提交后，于 `scripts/changelog.md` 当天日期节下追加一条简要记录与 commit hash。

---

## 6. 边界条件、异常处理与防新 Bug 设计

| 自检维度 | 潜在风险 / 边界场景 | 防护与兜底设计 |
| --- | --- | --- |
| **调用方全覆盖** | `ProjectDetailPage` 与 `FolderDetailPage` 共用 `AssetWaterfallList` → `AssetWaterfallItem` | 不改 props 签名；两处页面自动获得一致的左下角角标，零破坏。 |
| **状态与数据一致** | 新增交互/异步请求导致闪烁或列表重排 | 纯同步派生自 `asset.filename` / `asset.content_type`，零额外 state、零网络请求；`position: absolute` 不改变瓦片 `aspectRatio` 和瀑布流列分配结果。 |
| **边界与异常输入** | ① `content_type` 为 `null` / `undefined` / 大写 `VIDEO/QUICKTIME`；<br>② 文件名大写扩展名（`.LIVP`、`.MOV`）、无扩展名、多点文件名（`a.b.mp4`）；<br>③ `.ts` 源码文件；<br>④ 异常客户端给 `.livp` 填了 `video/*` MIME；<br>⑤ 无缩略图或缩略图加载失败（显示 `FileText` 兜底） | ① `(asset.content_type ?? '').toLowerCase()` 防空与大小写归一；<br>② `lastIndexOf('.')` + `.toLowerCase()`；<br>③ `VIDEO_EXTS` 刻意不含 `.ts`（与后端 `thumb_exts.py` 一致）；<br>④ `isLivpAsset` 先于 `video` 判定；<br>⑤ 角标不依赖 `showImg`，缩略图生成中/失败时仍可识别实况/视频。 |
| **老数据与向后兼容** | 历史资产缺少 `tags.live_video_key` 或 `content_type` 为 `application/octet-stream` | 判定不依赖 `tags.live_video_key`，且扩展名兜底覆盖 `octet-stream` 历史数据，老数据零兼容问题。 |
| **生命周期与资源** | 异步回调、监听器泄漏、老浏览器样式兼容 | 无副作用/定时器/监听器；`backdropFilter` 在不支持的旧浏览器中自动忽略并优雅回退为 `rgba(26, 26, 26, 0.62)` 实色半透明底。 |
| **存量路径防回归** | ① 点击角标区域误拦单击/双击/右键事件；<br>② hover 底部文件名浮层与角标重叠遮挡文件名；<br>③ 左上角选中对勾徽标冲突；<br>④ ESLint `react-refresh/only-export-components` 报错 | ① 角标设 `pointerEvents: 'none'` + `aria-hidden="true"`，事件完全穿透至卡片根节点；<br>② `badgeKind && !hover` 互斥渲染，零遮挡；<br>③ 选中徽标在 `top: 8, left: 8`，格式角标在 `bottom: 8, left: 8`，位置分离；<br>④ 新增工具函数与 `LivePhotoIcon` 均为模块私有（不 `export`），不触碰 HMR 规则。 |

---

## 7. 分步实施计划

- **Step 1：在 `AssetWaterfallItem.tsx` 实现格式判定与左下角角标渲染**
  - 前置依赖：无。
  - 改动内容：引入 `Play` 与 `isLivpAsset`，新增模块私有 `VIDEO_EXTS`、`getMediaBadgeKind`、`LivePhotoIcon`，在 `AssetWaterfallItem` JSX 中加入 `badgeKind && !hover` 左下角纯图标胶囊。
  - 本步自检标准：代码清晰无多余导出，角标带 `pointerEvents: 'none'` 与 `aria-hidden="true"`。
- **Step 2：静态检查与前端构建验证**
  - 前置依赖：Step 1 完成。
  - 改动内容：在 `material-storage/web/` 执行 `pnpm lint` 与 `pnpm build`。
  - 本步自检标准：ESLint 0 error / 0 warning，`tsc -b && vite build` 零报错并生成产物。
- **Step 3：页面功能与视觉回归验证**
  - 前置依赖：Step 2 通过。
  - 改动内容：在 `ProjectDetailPage`（小图/大图）与 `FolderDetailPage`（小图/大图）逐项核对第 8 节测试用例。
  - 本步自检标准：全部功能用例与存量回归用例通过；提交前同步更新 `scripts/changelog.md`。

---

## 8. 测试与验收方案

### 8.1 新增功能测试用例
1. **LIVP 识别（正常 + 边界）**：
   - `.livp` / `.LIVP` 文件在小图（5 列）与大图（2 列）左下角均显示【实况】同心虚线圆图标胶囊。
   - 缩略图加载失败或尚无缩略图的 `.livp` 文件，在 `FileText` 兜底卡片上仍正常显示左下角【实况】图标。
2. **视频识别（正常 + 边界）**：
   - 常见视频（`.mp4`、`.mov`、`.MOV`、`.webm`、`.m4v`）及扩展名兜底视频（`.mkv`、`.avi` 等，即使 `content_type` 为 `application/octet-stream`）左下角均显示【播放】实心三角图标胶囊。
3. **非目标格式零干扰**：
   - `.jpg` / `.jpeg` / `.png` / `.webp` / `.gif` / `.heic` / `.pdf` / `.md` / `.txt` / `.ts` 等文件左下角均**不显示**任何角标。
4. **Hover 互斥行为**：
   - 鼠标移入 livp/视频瓦片时，左下角角标立即隐藏，底部完整展示文件名浮层且不被遮挡；鼠标移出后，左下角角标恢复显示。
5. **明暗对比度与尺寸适配**：
   - 在左下角为纯白、纯黑、高饱和画面的缩略图上，角标清晰可辨；小图（22px）与大图（26px）视觉比例协调。
6. **多页一致性**：
   - 项目详情页（`/projects/:projectId/folders/:folderId`）与独立文件夹页（`/folders/:folderId`）的小图、大图视图均生效。

### 8.2 存量功能回归检查清单
- 在左下角角标区域直接执行：**单击**（项目详情页选中/取消选中；独立文件夹页打开详情）、**双击**（项目详情页打开 `AssetPreviewModal` 预览）、**右键**（弹出 `ExplorerContextMenu` 上下文菜单）均与点击瓦片其余区域行为一致。
- 选中态左上角焦糖橙对勾徽标与左下角格式角标互不干扰；深链高亮（`?asset=`）描边与定位滚动不受影响。
- PC「详情」表格视图与移动端 `<1024px` 视图无任何外观或行为变化。

### 8.3 自动化校验命令
在 `material-storage/web/` 目录运行：
```bash
pnpm lint
pnpm build
```

---

## 9. 风险评估与回滚方案

- **主要风险**：极低。仅涉及单个展示组件的局部 JSX 与纯函数，不改动数据流、状态管理、API 契约与权限逻辑。唯一主观风险是实况自定义 SVG 图标或胶囊尺寸在真实素材上的视觉体感可能需要微调（如 22px→24px 或透明度微调）。
- **回滚方案**：直接 `git revert` 该单文件提交（或还原 `material-storage/web/src/components/AssetWaterfallItem.tsx`）并重新执行 `pnpm build` 即可完全回退，无任何数据或配置副作用。
