# 重复文件检测异步作业化实施方案（scan 30s 超时根治）

- 日期：2026-12-24
- 状态：待实施
- 前序方案：`docs/qdev/2026-12-24-project-duplicate-cleanup.md`（本迭代只改其「scan 同步执行」一处架构，其余契约全部保持）
- 涉及范围：`material-storage/api/app/services/`、`api/app/workers/`、`api/app/routers/projects.py`、`web/src/`（types/hooks/弹窗）

---

## 1. 背景与根因（prod 实证）

- 用户徐一在 prod 对项目 `5dc6a713-08d9-4c94-9334-089b0720828b`（13,294 活跃文件 / size 候选 5,938）触发首扫：
  - `web/src/api/client.ts:21 axios timeout: 30_000` 客户端 30s 掐断；
  - 服务端扫描继续跑（逐文件回写 `content_hash`，速率 ≈200 文件/分钟，全程约 30 分钟），锁持有期间她重试全吃 409。
- nginx 两跳 `proxy_read_timeout 1800s`、跳板机 3600s——超时纯系前端 axios。
- 结论：同步 HTTP 承载无上界耗时的首扫是结构性错误；**用户已拍板走异步作业化根治**（对齐仓内 archive-download 的 arq job + Redis 状态 + 前端轮询既有模式）。

## 2. 目标与非目标

**目标**
1. POST scan 立即返回 `{job_id}`（<1s），哈希计算移入 ms-worker 的 arq job；
2. 前端弹窗轮询 job 状态，running 态展示实时进度（已算 X/Y + 百分比）；
3. 锁与防重入语义保持：scan job 与 sync clean 互斥；job 内每 60s 续期锁 TTL（根治前方案记档 P2「锁 TTL 300s < 首扫时长」）；
4. clean 保持同步语义不变，前端对 clean 请求单独放大 axios 超时到 600s。

**非目标**
- clean 不异步化（本轮不做）；
- 不做取消/终止 job 功能；
- 不改检测算法（size 预过滤 + SHA-256 懒计算缓存 + 敏感排除等全部保持）。

## 3. 已拍板决策

| 决策项 | 结论 |
| --- | --- |
| 修复路线 | 异步作业化（用户 2026-12-24 从三方案中选定「异步作业化根治」） |
| 作业基础设施 | arq job（复用 `app.state.arq_pool` 与 ms-worker）+ Redis 状态键，对齐 archive-download 模式 |
| clean | 保持同步；前端 axios 单独 timeout 600_000 |
| 锁 | scan job 启动时抢 `ms:dup_lock:{project_id}`，每 60s 续期；抢不到 → job 记 `failed(error="locked")`（前端复用现有 409 文案） |

## 4. 契约定义（前后端逐字对齐，不得改名）

### 4.1 Redis 键
- 状态键：`ms:dup_scan:{job_id}`，value 为 JSON 字符串，TTL **3600s**：
  ```json
  {"state": "running|done|failed",
   "progress": {"hashed": 1256, "total": 5938},
   "result": {…DuplicateScanOut 同构 dict…} | null,
   "error": "locked | <异常摘要>" | null}
  ```
- 防重入锁：`ms:dup_lock:{project_id}`（语义沿用前方案，scan 侧持有者从路由改为 worker job）。

### 4.2 API（挂载在 `routers/projects.py`，守门复用 `_load_duplicate_cleanable_project`）
1. **`POST /api/v1/projects/{project_id}/duplicates/scan`**（行为变更：不再同步扫描）
   - 守门不变；不再取锁；
   - `request.app.state.arq_pool` 缺失 → `HTTPException(503, "后台任务队列不可用")`；
   - `await arq_pool.enqueue_job("run_duplicate_scan_job", project_id=str(project.id), is_system_admin=is_system_admin, actor_user_id=str(user.id))`；
   - 返回 **`DuplicateScanStartOut`**：`{"job_id": str}`。
2. **`GET /api/v1/projects/{project_id}/duplicates/scan/status/{job_id}`**（新增）
   - 守门同 scan（状态可反推组信息，同等敏感面）；
   - 读 `ms:dup_scan:{job_id}`：无键 → `{"state": "not_found", "progress": null, "result": null, "error": null}`；
   - 有键 → 按键内 JSON 映射：`state` 原样；`result` 非 null 时 `DuplicateScanOut.model_validate(result)`；
   - 返回 **`DuplicateScanStatusOut`**：
     ```python
     class DuplicateScanProgress(BaseModel): hashed: int; total: int
     class DuplicateScanStatusOut(BaseModel):
         state: Literal["running", "done", "failed", "not_found"]
         progress: DuplicateScanProgress | None = None
         result: DuplicateScanOut | None = None
         error: str | None = None
     ```
3. **clean 端点零改动**（锁/重校验/同步语义保持）。

### 4.3 worker job（新增 `app/workers/duplicate_scan.py`，注册进 `app/workers/main.py`）
- 函数签名：`async def run_duplicate_scan_job(ctx, *, project_id: str, is_system_admin: bool, actor_user_id: str | None = None) -> None;`
- session/presign 自建（**照 `app/workers/batch_download.py` 既有模式**，动手前先读该文件对齐；worker 不用 permissions——scan 服务本就不需要）；
- 流程：
  1. 抢锁（SET NX EX 300，随机 token）；拿不到 → 写 `{"state":"failed","error":"locked"}` 后 return；
  2. 起后台协程每 60s 续期锁 TTL（`SET EX 300` 带 token 校验），job 结束/异常时取消；
  3. 初始写 `{"state":"running","progress":{"hashed":0,"total":0}}`；
  4. 调 `scan_project_duplicates(db, presign, project_id, is_system_admin=…, progress_cb=cb)`；
     `cb(hashed: int, total: int)` 由 service 触发（见 4.4），worker **节流写 Redis**（每 10 个文件或每 2s 至少一次）；
  5. 完成 → `{"state":"done","progress":{…终值…},"result":serialize_scan_result(result)}`；异常 → `{"state":"failed","error":<摘要>}`（`locked` 除外）；
  6. finally：取消续期、释放锁（GET==token 才 DEL）。
- Redis 读写用 `ctx["redis"]`（arq 即把 redis 传入 ctx；对齐 batch_download 的取用方式）。

### 4.4 service 变更（`services/duplicate_cleanup.py`，向后兼容）
- `scan_project_duplicates` 增 keyword-only 参：
  `progress_cb: Callable[[int, int], None] | None = None`；
  阶段 2 开始前回调 `(0, total)`；每算完一个文件回写 commit 后回调 `(hashed_now, total)`；
  **total = 本次需要计算哈希的候选数（`to_hash` 长度，缓存命中项不计入）**——二次扫描 total=0、hashed_now=0，前端「已算 X/Y」语义与之自洽；
  默认 None 行为零变化（既有调用方与 9 个单测不受影响）。
  （修订 2026-12-24 后端测试 P2-5：原文「拿到 candidates 总数」措辞不准，已按实现口径改写。）

### 4.5 序列化辅助（新增到 `services/duplicate_models.py`）
- `def serialize_scan_result(result: DuplicateScanResult) -> dict:` 产出与 `routers/projects.DuplicateScanOut` 字段同构的纯 dict（uuid→`str`、datetime→`.isoformat()`、嵌套 keep/remove/failed_assets 同理），供 worker 写 Redis；状态端点用 `DuplicateScanOut.model_validate(dict)` 反序列化（pydantic 会把 str 再校验回 UUID/datetime）。

### 4.6 前端契约（`web/src/`）
- `types.ts` 新增：
  ```ts
  export interface DuplicateScanStartOut { job_id: string }
  export interface DuplicateScanProgress { hashed: number; total: number }
  export interface DuplicateScanStatusOut {
    state: 'running' | 'done' | 'failed' | 'not_found';
    progress: DuplicateScanProgress | null;
    result: DuplicateScanOut | null;
    error: string | null;
  }
  ```
- `hooks.ts`：
  - `useScanProjectDuplicates(projectId)` 返回类型改 `DuplicateScanStartOut`（POST 不变）；
  - 新增 `useScanProjectDuplicatesStatus(projectId, jobId: string | null)`：useQuery，`enabled: !!jobId`，`refetchInterval: (q) => q.state.data?.state === 'running' ? 2000 : false`；
  - `useCleanProjectDuplicates(projectId)`：mutationFn 的 axios 调用加第三参 `{ timeout: 600_000 }`。
- `ProjectDuplicatesModal.tsx` 轮询改造：
  - `runScan` 成功拿 `job_id` 存 state → 轮询 hook 自动跑；
  - `state==='running'` → Spin + 「正在计算文件哈希… 已算 X / Y（Z%）」（total=0 时只显示文案）；
  - `state==='done'` → `setScanData(result)` 走既有渲染分支；`state==='failed'` → `error==='locked'` 走既有 conflict 分支，否则 errorMessage；`'not_found'` → 提示「检测任务已过期，请重新检测」；
  - seq 过期防护、关闭弹窗停轮询（enabled 随 open/jobId）、清理后自动重扫走同一异步流；
  - 二次确认红线文案、统计条、分组渲染、409 提示等全部保持。

## 5. 改动清单（文件级）

| 文件 | 动作 | 内容 |
| --- | --- | --- |
| `api/app/services/duplicate_cleanup.py` | 修改 | scan 增 `progress_cb` 参与两处回调（§4.4） |
| `api/app/services/duplicate_models.py` | 修改 | 增 `serialize_scan_result`（§4.5） |
| `api/app/workers/duplicate_scan.py` | 新增 | `run_duplicate_scan_job`（§4.3） |
| `api/app/workers/main.py` | 修改 | 注册新 job 函数 |
| `api/app/routers/projects.py` | 修改 | scan 端点改入队 + 新增 status 端点 + 两个模型；scan 端点摘锁 |
| `web/src/api/types.ts` | 修改 | 三个新类型 |
| `web/src/api/hooks.ts` | 修改 | scan 返回类型/新轮询 hook/clean 超时 |
| `web/src/components/ProjectDuplicatesModal.tsx` | 修改 | 轮询与进度展示 |
| `api/tests/test_duplicate_cleanup.py` | 修改 | 补 `serialize_scan_result` 单测 + 结构化集成用例（异步全链/锁互斥/续期/not_found 过期） |

约束红线（沿用前方案 §7）：不改 clean 同步语义、不改 `asset_purge.py`/`assets.py`、不跑本地 docker、单文件 ≤500 行、mypy strict 新代码零错、ruff 新文件零报错（全量存量基线不算）。

## 6. 测试功能点

1. `serialize_scan_result`：字段/嵌套/uuid-str/isoformat 与 `DuplicateScanOut.model_validate` 往返一致。
2. `scan_project_duplicates(progress_cb=…)`：阶段 1 后回调 (0,total)、每文件回调用递增 hashed（可用轻量 fake 或以代码审读+结构化用例覆盖，不强求 DB 单测）。
3. POST scan：<1s 返回 job_id；arq_pool 缺失 503；守门 403/404/409 语义不回归（409 仅 clean 或 job locked 场景）。
4. status：not_found / running(带 progress) / done(完整 result) / failed(locked 与异常) 四态。
5. 弹窗：打开→自动 scan→轮询进度→渲染；重新检测；清理后自动重扫异步流；关闭弹窗停轮询；409 文案保持。
6. 互斥：scan job 持锁期间 clean 409；clean 持锁期间新 scan job 记 locked。
7. 回归：既有 9 个 merge_user_labels 单测全绿；clean 同步链路、AdminGroups 开关、审计文案不受影响。

## 7. 部署注意

- 本迭代**后端+worker+前端三者须同版上线**：restart `ms-api` + `ms-worker`（两环境；worker 不重启则 job 名不存在，scan 503/排队无消费）。
- 迁移/FGA/.env/依赖：零变更。
- 兼容性：POST scan 响应结构变更属 breaking，但唯一消费方是同仓 web（同版发布）；App/MCP 不消费该端点。

## 8. 已知接受面（后端专职测试记档，不阻断）

1. **状态键未绑 project**（`ms:dup_scan:{job_id}` 键内不校验 project 归属）：持 A 项目权限者若获知 B 项目 job_id 可读 B 的扫描结果；job_id 为 uuid4 实际不可猜，且键设计即本方案 §4.1 原文——接受，不做绑定。
2. **并发 progress 写乱序**：fire-and-forget 写走连接池不同连接，理论上可乱序完成致 running 进度短暂回跳（下一拍自纠）；极低概率，接受。
3. **worker 侧 redis 为 arq 自建连接（无 decode_responses，GET 恒 bytes）**：全仓第一处在该客户端上做 token 比较，已用 `token.encode()` 显式约定并配 fake-redis 回归单测（tests/test_duplicate_scan_worker.py）钉死；后续任何人在 worker 侧复用此客户端比较字符串值时必须记得 bytes 语义。
