# iOS 后台上传·入伍过渡页 + 真后台丝滑(根治周期)

- 日期：2026-12-01
- 分支：`feat/ios-bg-enqueue`（自 liuqi e88eef6 切出）
- worktree：`E:\qbb\github_not_me\rushes-lab-feat-ios-bg-enqueue`
- 状态：方案定稿，待实施
- 前序：`docs/qdev/2026-11-27-ios-bg-upload.md`（11-30 合并 03a9058，真机复测暴露本周期问题）

## 1. 背景与目标

### 1.1 真机实证的根因（2026-11-30 14:06–14:10，四源证据对齐）

用户在「百度测试/testtt」选 30 个图文视频切后台，回前台弹错误报告 `POST …/complete connectionTimeout`。取证：

| 证据源 | 事实 |
|---|---|
| 客户端 11.log | 14:09:34.014 发 complete；挂起 63s 零活动；14:10:37.102 `[error_report] 网络异常 connectionTimeout`；14:10:38.107 重试 200 ✓ |
| prod ms-api 访问日志 | 报错那次 complete **根本没到服务器**；重试 06:10:38.275 到达 200 |
| prod DB | 26 个素材全部落库，无重复行 |
| 代码 | `transient_retry.dart` 只救任务；Dio 拦截器 `ms_api.dart:258-263` 对每次尝试独立上报，上传四请求无 `noErrorReport`；`error_report_controller` 无撤回机制 |

**三层根因**：
1. iOS 挂起冻结 Dart 定时器 → 回前台瞬间 15s connectTimeout 补刀 → 假超时；
2. 重试层管不到拦截器上报 → 救回来了还弹窗（本次「仍未解决」的直接原因）；
3. 后台只有「预签 4 片」在系统会话里，create/sign/complete 全依赖 Dart 活着 → 挂起即全停。

### 1.2 目标

- **G1 零误报**：回前台不再因挂起补刀的 connectionTimeout 弹错误报告页。
- **G2 后台主体传输**：iOS 切后台后，分片 PUT 由系统 background URLSession 持续传，不依赖 Dart 存活。
- **G3 过渡页**：iOS 选完文件显示「正在准备上传，请勿切换至后台」+ N/100 进度；入队完毕提示「已开始上传，现在可以后台运行啦~」。
- **G4 回前台静默补完**：complete 在回前台时自动静默完成（无弹窗/无手动重试）。
- **G5 Android 零变化**：Android 有前台服务，不显示过渡页、流程不变。

## 2. 红线闸口裁决（已过）

**服务端自动 complete 判定为成本离谱，本周期不做**，理由：
- 需新增 multipart 跟踪表 + worker 轮询 MinIO list_parts + 客户端 complete 降级为对账 → 横跨后端 worker/模型/权限/审计四层；
- 与现有「complete 时做权限复核」安全模型冲突（自动 complete 绕过 can_upload 二次校验）。

**替代形态**：分片全量入系统后台会话（G2 主体）；complete 仍走 Dart，回前台由对账流程自动静默补完（G4）。这是 iOS 平台允许的真实上限。

→ 本周期 = 过渡页 + 全量入队 + 回前台静默补完。改动面可控、无 worker/无新表/无迁移。

**遗留（另期评估）**：服务端自动 complete。

## 3. 组件拆分方案

### 3.1 后端（FastAPI，单文件 ≤500 行）

| # | 组件 | 职责 | 复用/新建 | 预估行数 |
|---|---|---|---|---|
| S1 | `routers/assets.py` | 批量签名端点 + complete 幂等分支 + status 端点 | 改造 | +90 |
| S2 | `services/presign.py` | `list_parts` 已有，无需改；复用 | 复用 | 0 |
| S3 | `models/__init__.py` | `UploadPartUrlsOut` / `UploadStatusOut` | 改造 | +25 |
| S4 | `services/upload_meta.py` | 新文件：会话元数据 Redis 键（create 写 / complete·abort 删 / 读校验） | 新建 | ~80 |
| S5 | `routers/assets.py` create/complete/abort | 接入 S4 元数据读写 | 改造 | +20 |
| S6 | `settings.py` | `presigned_part_ttl_seconds` 7200→21600 | 改造 | 1 行 |
| S7 | `tests/test_upload_batch_sign_idem.py` | 新测试文件 | 新建 | ~220 |

### 3.2 App 侧（Flutter，单文件 ≤500 行）

| # | 组件 | 职责边界 | 复用/新建 | 预估行数 |
|---|---|---|---|---|
| A1 | `core/api/assets_upload_api.dart` | API 编排：批量签名客户端、complete 幂等重试（先查 status）、四请求 noErrorReport | 改造 | 450→~500（新增逻辑放 A1b） |
| A1b | `core/api/upload_status_api.dart` | 新文件：会话对账客户端（status 查询、三态解析、`partRanges` 复用） | 新建 | ~90 |
| A2 | `services/ios_bg_task.dart` + `ios/Runner/IosBgTask.swift` | 新文件：`beginBackgroundTask` 桥（MethodChannel `ms/ios_bg_task`；begin 返回 taskId / end / expirationHandler 回调 Dart） | 新建 | Dart ~70 / Swift ~50 |
| A3 | `core/transfers/upload_enroller.dart` | 新文件：入伍编排器——按文件序驱动「建会话→批量签→全量 PUT 入队（不等完成）」，分批 yield，可取消，上报 N/M 进度 | 新建 | ~300 |
| A4 | `features/assets/upload_enroll_sheet.dart` | 新文件：过渡页 UI（全屏遮罩、进度、文案、取消） | 新建 | ~220 |
| A5 | `core/transfers/transfer_queue.dart` | 改造：lifecycle 挂载（resumed → 调对账）；`catchError` 的 isTerminal 守卫 | 改造 | 482→~510（**超 500**，见 D7） |
| A5b | `core/transfers/upload_reconcile.dart` | 新文件：对账逻辑（query status → 三态处置），queue 只调用 | 新建 | ~200 |
| A6 | `core/transfers/bg_part_put_channel.dart` | 改造：`enqueueOnly` 入队即返回 taskId；`resultOf(taskId)` 查终态/ETag（对账用） | 改造 | 317→~390 |
| A7 | `core/transfers/part_put_channel.dart` | 改造：接口加可选 `enqueueOnly` / `resultOf` 能力 | 改造 | 88→~110 |
| A8 | `core/transfers/transfer_task.dart` + `transfer_store.dart` | 改造：task 加可空 `enrolledParts`（快照兼容，缺失=旧格式） | 改造 | +30 |
| A9 | `features/assets/upload_pick.dart` + `upload_sheet.dart` | 改造：iOS 入口走入伍过渡页；Android 分支不动 | 改造 | +60 |
| A10 | `main.dart` | 改造：iOS 接线 `IosBgTask`、queue lifecycle 挂载 | 改造 | +8 |
| A11 | `test/core/transfers/upload_enroller_test.dart` 等 | 新建测试 | 新建 | 见 §8 |

### 3.3 依赖关系与数据流

```
选完文件(upload_pick)  ──iOS──►  showEnrollSheet(A4) ──驱动──► UploadEnroller(A3)
                                                                      │ 逐文件:
                                                                      │ create → signBatch(A1) → channel.enqueueOnly(A6)
                                                                      ▼
                                                      系统 background URLSession(分片全在队列)
                                                                      │ 入队完毕
                                                                      ▼
                                              toast「已开始上传,现在可以后台运行啦~」→ 自动收起
                                                                      │ 切后台(仍在入伍): IosBgTask.begin(A2) 续命
                                                                      ▼
                                                     系统 URLSession 持续传分片(不依赖 Dart)
                                                                      │ 回前台 resumed
                                                                      ▼
                        TransferQueue(A5) → UploadReconciler(A5b): 逐 running 上传查 status
                                 state=completed          → task done
                                 state=open ∧ parts 齐    → complete(幂等)
                                 state=open ∧ 不齐        → 保持 running, 进度按 parts 推进
                                 state=gone               → failed「上传会话已失效」
```

## 4. 数据库修改方案

不涉及。幂等判定读既有 `assets` 表（`minio_bucket`+`minio_key`+`deleted_at IS NULL`），无表/字段/索引变更。

## 5. 接口定义

### 5.1 批量签名 `GET /api/v1/assets/uploads/{upload_id}/parts?bucket=&key=&start=1&count=N`

| 项 | 定义 |
|---|---|
| 入参 | path `upload_id`; query `bucket` `key` 必填, `start` 默认 1, `count` 1–64 默认 1 |
| 返回 200 | `{ "urls": [{"part_number": int, "url": str}], "expires_in": int }` |
| 400 | `count` 超界 / `start` < 1 |
| 409 | 会话元数据不存在（未 create 或过期），或 bucket/key 与 create 登记不一致 |
| 认证 | 同 `sign_part`：至少认证 |

### 5.2 `POST …/uploads/{upload_id}/complete`（幂等化，契约不变）

| 场景 | 现状 | 改造后 |
|---|---|---|
| 首次 complete | 200 AssetOut | 不变 |
| 重复 complete（资产已入库，同 uploader，size 匹配）| 409 | **200 + 既有 AssetOut** |
| 重复 complete（资产不存在，如被 abort）| 409 | 409（不变） |
| 重复 complete（uploader 不同 / size 不匹配）| 409 | 409（不变） |

### 5.3 会话对账 `GET /api/v1/assets/uploads/{upload_id}/status?bucket=&key=`

| 项 | 定义 |
|---|---|
| 入参 | path `upload_id`; query `bucket` `key` 必填 |
| 返回 200 | `{ "state": "open"\|"completed"\|"gone", "parts": [{part_number,size,etag}] (open 时), "asset": AssetOut (completed 时), "expected_parts": int\|null }` |
| 认证 | 至少认证用户；同 sign_part |

`expected_parts`：create 时把 `size_bytes` 存入会话元数据，status 按 `ceil(size/16MB)` 回填，客户端据此判「齐/不齐」。元数据缺失（旧会话）→ `null`，客户端退化为「按本地已知总片数判」。

### 5.4 presign TTL

`presigned_part_ttl_seconds` 7200 → **21600（6h）**（`settings.py` 默认值；.env 可覆盖）。理由：后台吞吐受限，2GB 视频后台需 2h+，2h TTL 会中途过期。

## 6. 前端改动点（App）

- **F1** 上传四请求 `extra: {'noErrorReport': true}`（create/sign/complete/abort）→ G1。重试穷尽后异常照常上抛，队列卡片报失败（传输队列是唯一错误呈现方）。
- **F2** `_completeSession` 改 `retryMayHaveArrived: true`；`completeResponseLost` 命中时**先查 status**：`completed` → 视为成功（取 asset）；`open` 且 parts 齐 → 重发 complete；`gone` → 失败。`UploadAmbiguousException` 保留为最后兜底（status 查询本身也失败时）。
- **F3** resume 对账（见 3.3）。**不做 resume 主动 cancel**（会触发 abort 杀掉后台分片）。
- **F4** 入伍编排 + 过渡页（A3/A4）。
- **F5** `beginBackgroundTask` 桥（A2）：入伍进行中切后台 → 续命继续入队；入伍完成/到期 → end。
- **F6** iOS 全量入队模式下 `kSignAheadWindow` 窗口循环不再适用（整文件一次签完）；非 iOS / dio 通道路径**零变化**。

## 7. 后端改动点

- 批量签名端点 + 会话元数据 Redis 键 `upload:meta:{upload_id}`（create 写、complete/abort 删、TTL 7d）。
- complete 幂等分支（NoSuchUpload → 查 assets 表 → 同 uploader ∧ size 匹配 → 200）。
- status 端点（list_parts + assets 表 + 会话元数据三源合成三态）。
- `presigned_part_ttl_seconds` 默认 7200 → 21600。
- 孤儿 multipart 清理 cron：现有阈值复核（会话存活数从「2 在途」变「≤100 在途」）。

## 8. 测试功能点

### 8.1 后端（pytest，容器内跑）

| # | 用例 | 断言 |
|---|---|---|
| S-T1 | 批量签名 count=4 | 返回 4 条 url，part_number 1..4，expires_in=配置值 |
| S-T2 | 批量签名 count=65 / start=0 | 400 |
| S-T3 | 批量签名 bucket/key 与 create 不一致 | 409 |
| S-T4 | 批量签名会话未 create | 409 |
| S-T5 | complete 首次 | 200 + AssetOut |
| S-T6 | complete 重复（资产在）| 200 + 同一 asset id（幂等）|
| S-T7 | complete 重复但 uploader 不同 | 409 |
| S-T8 | complete 重复但资产不存在 | 409 |
| S-T9 | status open | state=open, parts=[...], expected_parts 正确 |
| S-T10 | status completed | state=completed, asset 非空 |
| S-T11 | status gone（会话死+无资产）| state=gone |
| S-T12 | status 认证 | 未登录 401 |
| S-T13 | TTL 默认值 | `presigned_part_ttl_seconds == 21600` |

### 8.2 App（flutter_test）

| # | 用例 | 断言 |
|---|---|---|
| A-T1 | 入伍 3 文件各 2 片，fake channel | create×3、signBatch×3(count=2)、enqueue×6；进度回调 1/3→2/3→3/3 |
| A-T2 | 入伍中途取消 | 已 create 的会话全部 abort；不再继续 create |
| A-T3 | 入伍单文件 create 失败 | 该文件标失败，继续下一个，最终汇总 skipped |
| A-T4 | 过渡页渲染 | 标题/进度 N/M/提示文案；完成后回调 fired |
| A-T5 | 对账 completed | task 置 done，doneBytes=total，不再发 complete |
| A-T6 | 对账 open+齐 | 重发 complete 一次 |
| A-T7 | 对账 open+不齐 | 保持 running，进度更新 |
| A-T8 | 对账 gone | failed + 文案「上传会话已失效」 |
| A-T9 | complete 响应丢失→status completed | 视为成功，不抛 Ambiguous |
| A-T10 | complete 响应丢失→status 查询也失败 | 抛 Ambiguous（兜底不变）|
| A-T11 | 上传四请求带 noErrorReport | 拦截器不调 onNetworkError |
| A-T12 | resume 对账置 done 后 worker 抛错 | 不翻回 failed（isTerminal 守卫）|
| A-T13 | IosBgTask begin/end/expire | fake channel 收到 begin；expire 回调触发 end |
| A-T14 | Android 平台 | 不显示过渡页，流程同旧（enqueueLocalUpload 直入队）|
| A-T15 | 回归：既有 `assets_upload_retry_test.dart` / `bg_part_put_channel_test.dart` / `transfer_queue_test.dart` 全绿 |

## 9. 模糊点与决策记录

| # | 模糊点 | 决策 | 理由 |
|---|---|---|---|
| D1 | 过渡页形态 | **全屏遮罩**（PopScope 禁返回键，提供「取消」按钮）| 阻止误触；底部面板易误关 |
| D2 | 小批量阈值 | iOS 入伍文件数 ≤3 且总片数 ≤4 时**跳过过渡页**（直接入队，无感）| 入伍 <2s 不值得打扰 |
| D3 | 中途切后台 | 申请 beginBackgroundTask 续命继续入队；过期未入完 → 挂起，回前台续入（已入队文件已在系统后台传）| iOS 唯一合法手段 |
| D3a | 续命到期时机 | 入伍完成或过期立即 end；**不在传输阶段持有**后台任务 | 传输由系统 URLSession 接管，无需续命 |
| D4 | 入队中取消 | 已 create 会话 abort + 已入队原生任务 cancel；未 create 的跳过 | 不留孤儿会话 |
| D5 | 批量签名安全 | create 写会话元数据 Redis 键，批量签名校验 bucket/key 匹配 | 既有单签名无校验是存量缺口，批量端点必须补，否则放大 64× |
| D8 | 对账时机 | resumed 时一次性；对账期间新 resumed 去抖 2s | 防抖动重复查询 |
| D9 | 进度口径 | 入队阶段 N/M（文件数）；传输阶段沿用字节进度（按 status.parts 回填）| 两阶段语义不同 |
| D10 | presign TTL | 7200→21600 | 后台传输时长 |
| D11 | 服务端自动 complete | **不做**，记遗留 | 红线闸口（§2）|
| D12 | Android | 零变化，不显示过渡页 | 有前台服务 |
| D13 | 对账时 running 任务无 uploadId（仍在 create 中）| 跳过对账，让其自然重试 | 无会话可查 |
| D14 | 入伍完成后的槽位语义 | 入队完成即视为该任务「已入伍」，不再占 TransferQueue 并发槽（分片由系统传）；complete 阶段重新申请槽位 | 否则 100 文件全卡在 2 槽上 |

## 10. 已知限制与遗留

- **complete 仍在 Dart**：后台分片传完但未 complete 的会话要等回前台才入库（素材列表在回前台前看不到）。服务端自动 complete 另期评估。
- 插件 `requestTimeout` 默认 60s：后台网络抖动时分片可能因 request 超时失败（retries=0 不重试）。本周期不调；若真机复现，下批加 `configure` 调大 + 分片级重试。
- 孤儿 multipart cron 阈值需随 TTL 调整后复核（运维项）。
- 真机验收清单见 §11。

## 11. 真机验收清单（人工，iOS）

| # | 步骤 | 预期 |
|---|---|---|
| T1 | 选 30 个图文视频，入伍完成提示后切后台 3 分钟，回前台 | 零错误报告；进度连续；回前台自动补完；30 个全部入库 |
| T2 | 选 100 张图，入伍进行中切后台 | 续命继续入队；回前台过渡页显示剩余并续入 |
| T3 | 入伍中点取消 | 无孤儿会话（服务端 uploads 无残留）|
| T4 | 选 3 个以内 | 不显示过渡页，直接上传 |
| T5 | Android 同操作 | 行为与旧版一致 |
| T6 | 选含 1GB 视频，切后台 | 进度持续增长；回前台 complete 成功 |
