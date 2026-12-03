# 需求文档:统计面板新增「文件数量统计」(2026-12-03)

需求来源:用户指令——统计面板新增【文件数量统计】,权限机制、搜索条件参考【文件上传数量统计】;
区别仅在于查询的是**当前总数**(不选时间范围);仅 PC 端(web)新增。

前置调研:2026-12-03 只读调研已实测(prod 67,560 活资产):全量 78 项目聚合 58ms(纯前缀)/
104ms(完整口径);调用量 `/projects` 698 次 vs `/stats/uploads` 4 次(48h)——放统计面板
频率足够低,实时聚合零新增基础设施。**红线评估:可行、成本合理,直接进入方案。**

## 1. 背景与目标

上传统计(`/admin/upload-stats`)回答「一段时间内传了多少」;用户还要回答「**现在一共有多少**」。
本需求在统计面板新增第三张卡「文件数量统计」:按项目统计**当前库存**的四分类计数 + 全项目汇总,
筛选条件与权限机制完全沿用上传统计,**无时间范围**(时间维度天然 = 全部历史)。

## 2. 功能点明细(逐条可验收)

1. 统计面板 `/admin/stats` 新增「文件数量统计」卡片,显隐 = `me.is_upload_stats_viewer ?? me.is_system_admin`(D1);整卡可点进新页。
2. 新页 `/admin/asset-stats`:按项目分行四分类计数(生活图文/口播视频/生活视频/其他)+ 合计列;汇总行「全部项目汇总」置顶首行(含 rows 为空时的全 0)。
3. 查询的是**当前库存**:不带任何时间条件,包含全部历史资产;软删资产不计;归档/软删项目不进任何口径。
4. 搜索条件:仅项目多选(数据源 useAllProjects,防 >100 截断);不选 = 全部 in-scope 项目;无日期选择器。
5. 手动触发:点「查询」才发请求(D2);已选项目 >200 前端 warning 拦截(与上传统计同款文案)。
6. 权限:后端守门 `require_upload_stats_viewer`(is_org_admin ∨ (stats_viewer ∧ upload_stats_viewer),系统 admin 直通);页面 me 层 Alert 守卫 + 后端 403 兜底双层。
7. 数据权限 = 盲搜同款 folder 级零泄露(系统 admin 直通;public 分支同加项目活性收紧)——逐字沿用上传统计实现。
8. 分类口径与上传统计**完全一致**(D3):livp > 口播视频 > 生活视频 > 图片,每资产恰落一桶,total = 四桶之和 ≡ count(*);livp 计入生活图文。
9. 响应契约与上传统计同形(rows + summary;rows 排序 total desc → project_name asc;summary = rows 逐列求和后端为准)。
10. 仅 web(PC)新增;Flutter App 不涉及;不新增数据库对象;不新增迁移。

## 3. 组件拆分方案

| 组件 | 文件 | 职责边界 | 复用映射 | 预估行数 |
| --- | --- | --- | --- | --- |
| 资产统计路由 | `api/app/routers/asset_stats.py`(新) | GET /assets 端点:parse_project_ids + 调 service,无时间参数 | 照抄 `routers/upload_stats.py` 骨架;parse_project_ids 直接 import 复用 | ~85(新) |
| 服务层窗口可选 | `api/app/services/upload_stats.py`(改) | `stats()` 的 from_dt/to_dt 改可选,None = 不加 created_at 谓词(全量库存);分类 CASE/_folder_filter/宇宙拼装/排序/summary 全部单点零双实现 | 既有代码改造复用,不复制查询 | +25(总 ~371) |
| 路由注册 | `api/app/main.py`(改) | import asset_stats + include_router(prefix=/api/v1/admin/stats, dependencies=gate) | 照 upload_stats 注册块 | +8 |
| 前端 hook | `web/src/api/hooks.ts`(改) | `AssetStatsParams` + `useAssetStats`(queryKey `admin-asset-stats`);类型别名复用 UploadStats 类型;project_ids 逗号串序列化铁律同款 | 复用 useUploadStats 形态 | +45 |
| 资产统计页 | `web/src/pages/AdminAssetStatsPage.tsx`(新) | 页面:无日期的项目多选 + 查询 + 汇总置顶表;me 守卫 Alert;>200 拦截;空态引导 | 照 `AdminUploadStatsPage.tsx` 减日期件 | ~185(新) |
| 面板卡片 | `web/src/pages/AdminStatsPanelPage.tsx`(改) | 第三卡片(显隐同 upload flag,icon lucide `Files`);NoModuleAlert 条件加 showAsset | 既有 modules 数组追加 | +14 |
| 路由守卫 | `web/src/App.tsx`(改) | `/admin/asset-stats` 路由 + 注释 + lazy import | 照 upload-stats 路由块 | +5 |
| 后端测试 | `api/tests/test_asset_stats.py`(新) | 见 §7;镜像 test_upload_stats.py 的 fixture/造数手法 | 复用其 client fixture 模式 | ~280(新) |

依赖关系:前端只吃 §5 契约,与后端并行;测试用例包并行。数据流:页面 → useAssetStats → GET /api/v1/admin/stats/assets → UploadStatsService.stats(from_dt=None, to_dt=None)。

单文件长度:全部 ≤500 行;`upload_stats.py` 改后 ~371 行,余量充足。

## 4. 数据库修改方案

不涉及(零表/零列/零索引/零迁移)。纯只读聚合,复用既有 assets/folders/projects 表与 OpenFGA tuple。

## 5. 接口定义

`GET /api/v1/admin/stats/assets`(守门 require_upload_stats_viewer;router 级 dependencies=gate 同 uploads)

- 入参(query):
  - `project_ids: str | None`(可选)——逗号分隔项目 id 单参数契约;空串/缺省 = 全部 in-scope;不可见/归档/已删 id 静默丢弃(不 403 防探测);上限 200,超限 422;非法 UUID 422。**无 date_from/date_to**。
- 返回(复用 `UploadStatsOut` 形状):
  - `rows: [{ project_id: UUID, project_code: str, project_name: str, life_images: int, voice_videos: int, life_videos: int, others: int, total: int }]`(total desc → project_name asc;宇宙项目零填充 ∪ folder 级 grant 补充行)
  - `summary: { life_images, voice_videos, life_videos, others, total }`
- 错误码:401 未认证;403 非授权查看者;422 project_ids 非法/超限。
- 语义区别(与 /stats/uploads 唯一差异):**不按 created_at 过滤** = 当前库存(含全部历史)。

## 6. 前端改动点 / 后端改动点

- 后端:`routers/asset_stats.py`(新)、`services/upload_stats.py`(窗口可选)、`main.py`(注册)、`tests/test_asset_stats.py`(新)。
- 前端:`hooks.ts`、`AdminAssetStatsPage.tsx`(新)、`AdminStatsPanelPage.tsx`、`App.tsx`。
- 明确不做:App 端、日期筛选、livp 单列、物化/缓存层、新权限 flag、新迁移。

## 7. 测试功能点

后端(容器 pytest,镜像 test_upload_stats.py 造数手法):
1. admin 不传 project_ids:返回全部活性项目 rows(零填充)+ summary;**老资产(任意 created_at)计入**——与窗口版区分的核心断言。
2. 软删资产不计;归档/软删项目不进 rows(即便其下有资产)。
3. project_ids:指定 id 过滤生效;不可见 id 静默丢弃;非法 UUID 422;201 个 422;恰 200 放行。
4. 非 admin:folder 级 grant 项目不可见但有数 → 补充行现形;public 项目非敏感 folder 计入;sensitive 未受邀不计(零泄露)。
5. 权限矩阵:org admin 200;stats_viewer ∧ upload_stats_viewer 200;仅 stats_viewer 403;仅 upload_stats_viewer 403;普通用户 403。
6. 分类口径表驱动:livp→生活图文;口播目录视频→口播视频;普通 .mp4→生活视频;.png→生活图文;.txt→其他。
7. 恒等式:total = 四桶之和(响应逐行断言);summary = rows 逐列求和。
8. 排序 total desc → project_name asc。

前端(tsc + build + dev 手测):
9. 面板第三卡片按 upload flag 显隐;两卡齐现/只现其一/全无(Alert)。
10. 页面守卫:无 flag 时 Alert;后端 403 全局静默兜底。
11. 选 2 项目查询 → 请求为单参数 `project_ids=a,b` 逗号串(禁 `project_ids[]=`)。
12. >200 warning 拦截不发请求。
13. 汇总行置顶;rows 空仍显全 0 汇总;未查询时空态引导文案。
14. 回归:/admin/upload-stats 页行为不变(改动 stats() 签名后既有 test_upload_stats.py 必须全绿)。

## 8. 模糊点与决策记录(用户要求全程不问,PM 自行拍板)

- **D1 权限复用**:沿用 `upload_stats_viewer` 授权(机制同款:is_org_admin ∨ (stats_viewer ∧ upload_stats_viewer)),**不新增**授权 flag。理由:同一数据域(assets)同一敏感级,上传统计与库存统计天然同受众;零新增管理员配置面;未来如需独立控权,加 `asset_stats_viewer` flag 属小改(记遗留)。
- **D2 手动触发**:保留「查询」按钮形态(与上传统计页一致),不做挂载自动查询。理由:多选项目过程中逐次自动发请求会形成请求风暴;与参考页交互一致,学习成本零。
- **D3 livp 计入生活图文**:与上传统计口径逐字一致(livp > 口播 > 生活视频 > 图片,单点复用 `_CATEGORY_CASE`)。理由:跨模块同口径,两页数字可互相验证(库存 = 全时间窗上传 + 存量);调研期「livp 单独列」建议不采纳——口径分叉会让两模块数字无法对账。
- **D4 服务单点复用**:改 `stats()` 窗口参数可选,而非复制一份无窗口查询。理由:分类 CASE/folder 权限过滤/宇宙拼装是权限敏感代码,双实现必漂移;签名改动向下兼容(uploads 路由仍传两参)。
- **D5 端点命名**:路由文件 `routers/asset_stats.py`,端点 `GET /api/v1/admin/stats/assets`,页面路由 `/admin/asset-stats`。理由:与 uploads/assets 资源名词及 upload-stats 页面路由形态对齐。
- **D6 测试时机**:合并后部署 dev 再跑专职测试(容器 pytest + dev 实测),符合用户指定的「合并→清 worktree→部署 dev→测试→prod」顺序;合并前 PM 验收以静态检查(ruff/mypy/lint/build)+ diff 对账为准。

## 9. 既有资产盘点(复用清单)

- `services/upload_stats.py`:_CATEGORY_CASE、_folder_filter、parse_project_ids、宇宙/补充行拼装、排序与 summary——全部直接复用(D4)。
- `deps.py`:require_upload_stats_viewer(D1 直接挂)。
- `models/__init__.py`:UploadStatsOut/Row/Totals 形状直接复用(response_model 同类,OpenAPI 单 schema,注释说明双端点共用)。
- `hooks.ts`:useAllProjects(项目多选数据源)、UploadStats 类型族、useUploadStats 的逗号串序列化写法。
- `AdminUploadStatsPage.tsx`:汇总行置顶哨兵、summaryCellProps、CategoryHint、>200 拦截、双层守卫形态——逐项照搬适配。
- `main.py`:gate 依赖 + prefix 注册块形态。
