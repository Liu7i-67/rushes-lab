"""项目重复文件检测/清理单测(前序方案 2026-12-24-project-duplicate-cleanup.md §5.5 + 异步方案
2026-12-24-duplicate-scan-async-job.md §4.5/§6)。

只测纯函数契约,不依赖 DB / MinIO / OpenFGA / Redis,开发机直接 `uv run pytest
tests/test_duplicate_cleanup.py` 即可跑(无容器环境也可):merge_user_labels(前序 §5.5)与
serialize_scan_result(异步 §4.5,worker 写 Redis 状态键前的扫描结果纯 dict 化)。集成级(容器)
用例不写代码,以结构化清单形式附在本 docstring 末尾,供 shserver / hh2 dev 验证机人工或容器执行时对照。

merge_user_labels 契约(2026-12-24 方案 §5.5 第 2 条,与并行实现包定死):
  - 签名: merge_user_labels(base_labels: list[str], extra_lists: list[list[str]]) -> list[str]
  - base_labels 原顺序原样保留作为基础(不做额外去重);
  - 按顺序遍历 extra_lists 中每个标签列表、每个标签;
  - 标签 strip() 后为空 -> 跳过;
  - strip() 后长度 > 64 -> 跳过(不截断,保 ARRAY(String(64)) 约束不破);
  - 未在结果中出现过的才追加(去重保序)。

────────────────────────────────────────────────────────────────────────
集成级结构化用例清单(前序方案 §9.1 第 2-5 条转结构化用例;注释形式,无代码)
  计数口径:同步迭代 12 条 [IT-*] + 异步迭代 8 条 [AT-*](见清单末尾)= 20 条。
────────────────────────────────────────────────────────────────────────
⚠ 红线(CLAUDE.md 2026-10-20):容器集成测试**禁止在开发机本地 docker 跑**
  (历史:MinIO 测试桶曾吃满 181G E 盘),一律走 shserver 验证机或 hh2 dev;
  开发机本地只允许跑本文件的纯函数单测。

通用前置(以下每条用例均隐含):
  - 目标验证机(shserver / hh2 dev)compose 栈已起:ms-api / ms-worker /
    ms-postgres / ms-redis / ms-minio;
  - 已跑 scripts/seed_demo_data.py(契约账号 Evan=org admin / outsider);
  - alembic 已 upgrade 到 20261224_0028(assets.content_hash 列 + 索引);
  - OpenFGA model 已 push(store.fga.yaml 含 organization#duplicate_cleaner
    relation)并重启 ms-api / ms-worker;
  - 测试前 docker compose exec -T ms-redis redis-cli FLUSHALL 清登录限流
    (CLAUDE.md:不清会把后续登录用例锁成 429 假红)。

[IT-D1] 检测-正常路径:跨目录同内容 3 份归 1 组,keep=最早
  前置:Evan 登录;项目 P 下有目录 A、B(A 先建)。
  步骤:1) 向 A 单传 img.jpg;2) 稍后向 B 单传同一文件;3) 向 B 分片上传第三份
    同一文件(使三者 etag 互不相同);4) 调 POST
    /api/v1/projects/{P}/duplicates/scan。
  期望:三者归为 1 组(content_hash 相同;etag 不同不影响判重);keep=第 1 份
    (组内 created_at ASC, id ASC 最早);remove=第 2、3 份。

[IT-D2] 检测-缓存命中:二次扫描零现算
  前置:IT-D1 已成功执行过一次 scan。
  步骤:同一项目再次 POST /duplicates/scan。
  期望:分组结果与首次一致;hashed_now_count == 0(全部命中 content_hash 缓存)。

[IT-C1] 清理-正常路径:待删标签去重合并到保留件
  前置:IT-D1 的组存在;第 1 份已有 user_labels=[t0],第 2 份打 [t1, t2],
    第 3 份打 [t2, t3]。
  步骤:POST /duplicates/clean,groups=[{keep_asset_id=第1份,
    remove_asset_ids=[第2份, 第3份], content_hash=组哈希}]。
  期望:第 1 份 user_labels 变为 [t0, t1, t2, t3](去重保序);与预览弹窗
    merged_labels 一致;清理结果 merged_group_count 计 1。

[IT-C2] 清理-物理删除证据:DB / MinIO / 审计三方一致
  前置:IT-C1 已成功。
  步骤:1) 查 DB 中第 2、3 份 asset 行;2) MinIO head 对应原对象与缩略图对象;
    3) 查审计事件(AdminAuditPage 或 audit_events 表)。
  期望:两行已物理删除;HDD 原对象与 SSD 缩略图均 NoSuchKey;审计含
    asset_purged(source="duplicate_cleanup",带 kept_asset_id / content_hash)
    与汇总事件 project_duplicates_cleaned。

[IT-P1] 权限-未开组开关:入口隐藏 + 直调 403
  前置:普通用户 U(非系统 admin)所在组未开「允许组成员检测与清理重复文件」。
  步骤:1) U 刷新项目详情页观察工具栏;2) U 直调 POST /duplicates/scan。
  期望:工具栏不出现「重复文件」按钮;API 返回 403 Forbidden。

[IT-P2] 权限-开启组开关:刷新生效、可检测可清理
  前置:管理员可进入 AdminGroupsPage 操作 U 所在组。
  步骤:1) 开启该组 duplicate_cleaner 开关并保存;2) U 重新登录/刷新拉 /me;
    3) U 打开项目详情页发起检测并执行一次清理。
  期望:/me 返回 is_duplicate_cleaner=true;工具栏按钮出现;scan 与 clean 均成功。

[IT-P3] 权限-敏感目录:结果零泄露 + 伪造敏感 asset_id 被拒
  前置:项目含 is_sensitive=true 目录 S,S 内有与普通目录内容相同的重复文件;
    操作者为已开 duplicate_cleaner 的非系统 admin U。
  步骤:1) U 调 /duplicates/scan;2) U 手工把 S 内敏感 asset_id 塞进 clean
    请求的 remove_asset_ids 提交。
  期望:scan 结果不含 S 内任何文件(敏感素材存在性零泄露,与标签盲搜同款硬
    验收);clean 中敏感项被拒绝/跳过并记 skipped(reason="sensitive_forbidden"),
    同请求内其余正常项不受影响。

[IT-P4] 权限-系统管理员:检测与清理覆盖全项目
  前置:系统管理员登录;项目含敏感目录重复文件。
  步骤:调 /duplicates/scan 后对全部组执行 /duplicates/clean。
  期望:结果与清理覆盖整个项目(含 is_sensitive=true 目录,无排除)。

[IT-B1] 边界-0 字节文件不入重复组
  前置:项目内存在 size_bytes=0 的占位文件(即使与其他文件同名同"内容")。
  步骤:调 /duplicates/scan。
  期望:0 字节文件不出现在任何重复组,candidate 统计亦不含。

[IT-B2] 边界-伪造 content_hash 的清理请求被拦截
  前置:已有一组重复;将 clean 请求中的 content_hash 换成任意其它 64 位 hex。
  步骤:POST /duplicates/clean(带伪造 hash)。
  期望:该组整组跳过,记 hash_mismatch,不发生任何物理删除与标签合并。

[IT-B3] 边界-待删文件含 notes 的预览醒目提示
  前置:某待删重复文件 notes 非空。
  步骤:打开检测弹窗查看对应组预览。
  期望:该文件行展示醒目 Badge(如「含备注(不会自动合并)」);notes 不被合并。

[IT-B4] 边界-同项目并发检测/清理返回 409
  前置:同项目已有一个未结束的 scan(大项目首扫更易观察)或 clean。
  步骤:并发再发起一次 scan 或 clean。
  期望:后到请求收到 409 Conflict(项目级 Redis 锁 ms:dup_lock:{project_id});
    前一个完成后锁释放,可再次正常发起。
────────────────────────────────────────────────────────────────────────
异步迭代集成用例(2026-12-24-duplicate-scan-async-job.md §6 全量转结构化;注释形式,无代码)。
  scan_project_duplicates(progress_cb=...) 需要 db + presign,不写 DB 单测,以容器集成用例覆盖;
  回归交叉引用(§6 第 7 条):clean 链路/审计 = IT-C1/IT-C2、组开关 = IT-P2、锁 409 = IT-B4,
    加既有 9 个 merge_user_labels 单测 + serialize 系列单测构成无容器回归基线。
────────────────────────────────────────────────────────────────────────

[AT-1] 异步-POST scan 立即返回 job_id,不再同步阻塞(§6 第 3 条)
  前置:ms-api 与 ms-worker 已同版重启(worker 不重启则 job 名不存在、排队无消费);Evan(已开
    duplicate_cleaner)登录;项目 P 为需现算哈希的首扫。
  步骤:1) 计时调 POST /api/v1/projects/{P}/duplicates/scan;2) 在 ms-worker 日志确认
    run_duplicate_scan_job 已接单;3) 构造 arq_pool 缺失场景(去掉队列配置重启 ms-api)再调;
    4) 守门负路径复测(未开组开关账号 / 不存在的项目 id)。
  期望:1) <1s 返回 {"job_id": <str>}(DuplicateScanStartOut),不再返回完整 DuplicateScanOut,
    HTTP 不再承载扫描时长(axios 30s 超时不再触发);3) 返回 503「后台任务队列不可用」;
    4) 403/404 守门语义不回归(409 仅属 clean / job locked,见 IT-B4/AT-3)。

[AT-2] 异步-状态轮询:not_found -> running(progress 递增) -> done(§6 第 4 条)
  前置:AT-1 已拿到 job_id J;另备从未存在过的假 job_id;P 首扫量足够大(2s 轮询能采到
    running 样本)。
  步骤:1) 假 job_id 调 GET /api/v1/projects/{P}/duplicates/scan/status/{job_id};2) 用 J 以
    ~2s 轮询至 done;3) 与同条件同步版结果对照;4) redis-cli 查 ms:dup_scan:{J}。
  期望:1) 返回 {"state":"not_found","progress":null,"result":null,"error":null};2) running
    期间 progress.hashed 单调不减,total 在阶段 1 结束后即为候选终值;3) done 时 result 与同
    步版 DuplicateScanOut 逐字段一致(分组/keep/remove/merged_labels/统计三键/failed_assets),
    progress 为终值,error 为 null;4) 状态键 value 为 JSON 字符串。

[AT-3] 异步-锁互斥:scan job 持锁期间 clean 409;clean 持锁期间新 scan job 记 failed(locked)
    (§6 第 6 条)
  前置:同前;大项目首扫拉长 scan job 时长;大组(接近 500 待删上限)拉长同步 clean。
  步骤:1) scan job running 期间 POST /duplicates/clean;2) 同步 clean 进行中再 POST scan 拿
    新 job_id 并轮询 status;3) 两个场景结束后各再发起一次。
  期望:1) clean 收到 409(文案与既有锁冲突提示一致,前端无回归);2) 新 job 变 state=failed
    且 error=="locked",前端走既有 conflict 文案分支;3) 锁释放后均可正常发起并成功。

[AT-4] 异步-锁续期:时长 >300s 的扫描 job 锁中途不过期(60s 续期实证)
  前置:构造总时长 >300s 的首扫(或 job 内临时注入延迟);redis-cli 可观察
    ms:dup_lock:{project_id} 的存在性与 TTL。
  步骤:1) 启动 scan job;2) 在 T+120 / T+240 / T+300 / T+360 各查一次锁键与 status;3) 等
    job 自然结束再查锁键。
  期望:任意时刻锁键均存在(每次续期后 TTL 回到 ~300s,不存在降到 0 的窗口);期间第三方
    scan/clean 持续 409/locked,无「锁中途过期被第二个作业抢走」竞态;job 结束后锁释放
    (GET==token 才 DEL),后续请求恢复正常。

[AT-5] 异步-worker 异常与状态键过期:failed(异常摘要);TTL 3600s 到期后 not_found(§6 第 4 条)
  前置:可注入 worker 侧异常(如临时停 ms-postgres);redis-cli 可查状态键。
  步骤:1) 触发注定失败的 job 并轮询 status;2) 查 ms:dup_scan:{job_id} 的 TTL;3) 对已 done
    的 job 状态键静置 >3600s(或手动 DEL 模拟过期)后再查 status。
  期望:1) state=failed 且 error 为可读异常摘要(非 locked,无堆栈泄露);2) 状态键 TTL 为
    3600s;3) 键过期后 status 返回 not_found 四 null 形状,前端提示重新检测。

[AT-6] 异步-二次扫描缓存命中在异步流保持(hashed_now=0)
  前置:项目 P 已完成过一次成功 scan(全量 content_hash 已回写),即 IT-D2 的异步版。
  步骤:再次 POST scan -> 轮询至 done,与首次结果对照。
  期望:分组与统计和首次一致;result.hashed_now_count==0;running 期间 progress 终值 hashed==0
    (全量命中 content_hash 缓存,零现算)。

[AT-7] 异步-progress_cb 回调异常不炸扫描(后端防御;代码审读 + 可选注入)(§6 第 2 条)
  前置:worker 对 progress_cb 的节流写 Redis 包装已实现;可选构造回调持续抛错环境(如断开
    worker -> redis 网络)。
  步骤:1) 代码审读 services/duplicate_cleanup.py:两处回调(阶段 1 结束后 (0,total) 与每文件
    回写 commit 后 (hashed_now,total))均在 try/except 内吞异常,不向扫描主流程传播;
    2) (可选)注入回调抛错环境跑一次完整扫描。
  期望:回调异常仅记日志,作业照常 state=done 且 result 完整;进度可能停在旧值,但作业不失败、
    锁正常释放。

[AT-8] 前端-轮询生命周期(标明:人工 / e2e;异步方案 §4.6、§6 第 5 条)
  前置:前后端同版部署;Evan 登录 web 打开项目重复文件弹窗。
  步骤:1) 打开弹窗观察自动发起 scan 与状态轮询;2) running 态观察进度文案(「正在计算文件哈希...
    已算 X / Y(Z%)」,total=0 时只显示文案);3) done 后观察分组渲染;4) 执行一次清理并观察
    完成后的自动重扫;5) done 后关闭弹窗;6) 分别构造 failed(locked)与 not_found(过期)场景
    观察提示。
  期望:running 实时进度;done 渲染与同步版一致;清理后自动重扫走同一异步流(拿新 job_id 续轮询);
    关闭弹窗后 status 轮询停止(网络面板可见);locked 复用既有 409 文案,not_found 提示「检测
    任务已过期,请重新检测」;seq 过期防护生效(迟到的旧响应不覆盖新状态);二次确认红线文案/
    统计条/409 提示不变。
────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel

from app.services.duplicate_cleanup import merge_user_labels
from app.services.duplicate_models import (
    DuplicateAssetItem,
    DuplicateFailedItem,
    DuplicateGroup,
    DuplicateScanResult,
    serialize_scan_result,
)

# ─── 空输入 ──────────────────────────────────────────────────────────────────


def test_empty_base_and_empty_extras_return_empty_list() -> None:
    """base 与 extras 均为空 -> 返回 []。"""
    assert merge_user_labels([], []) == []


def test_base_with_all_empty_extra_lists_returns_base_unchanged() -> None:
    """base 非空、extras 全是空列表 -> base 原样返回(顺序不变,无追加)。"""
    base = ["alpha", "beta", "gamma"]
    assert merge_user_labels(base, [[], [], []]) == ["alpha", "beta", "gamma"]


# ─── 追加与去重保序 ──────────────────────────────────────────────────────────


def test_disjoint_extras_appended_in_order_after_base() -> None:
    """extras 与 base 无交集 -> 按 extras(列表间+列表内)顺序追加在 base 之后。"""
    result = merge_user_labels(["base1"], [["x1", "x2"], ["x3"]])
    assert result == ["base1", "x1", "x2", "x3"]


def test_intersecting_extras_not_duplicated_and_base_order_preserved() -> None:
    """extras 与 base 有交集 -> 交集标签不重复追加,base 原顺序不动。

    交集成员带首尾空白(如 "  a  ")也按契约先 strip 再判重,不产生第二份 "a"。
    """
    result = merge_user_labels(["a", "b", "c"], [["c", "  a  ", "new"]])
    assert result == ["a", "b", "c", "new"]


# ─── 空白与超长防御 ──────────────────────────────────────────────────────────


def test_surrounding_whitespace_labels_are_stripped_then_merged() -> None:
    """含首尾空白的标签按 strip 后的值并入(追加的是去空白后的值,非原样)。"""
    result = merge_user_labels(["keep1"], [["  new-tag  "]])
    assert result == ["keep1", "new-tag"]


def test_pure_whitespace_labels_are_skipped() -> None:
    """strip 后为空的标签(空格/制表/换行/混合)一律跳过,不追加。"""
    result = merge_user_labels(["base"], [["   "], ["\t", "\n", " \t\n "], []])
    assert result == ["base"]


def test_label_length_64_merged_and_65_skipped_without_truncation() -> None:
    """长度恰 64 -> 并入;长度 65 -> 跳过且不截断(截断会产生 64 长伪标签)。"""
    label_64 = "a" * 64
    label_65 = "b" * 65
    result = merge_user_labels([], [[label_64, label_65]])
    # 若实现错误地把 65 截断成 64,"b"*64 会出现在结果里;契约要求整体跳过
    assert result == [label_64]


# ─── 多列表顺序敏感性 ────────────────────────────────────────────────────────


def test_multiple_extra_lists_order_sensitive_no_cross_list_dup() -> None:
    """多个 extra_lists 严格按序处理:后一列表中已并入的标签(含带空白变体)不重复。"""
    result = merge_user_labels(
        [],
        [
            ["alpha", "beta"],
            ["gamma", "  beta  ", "alpha"],  # beta 已并入(strip 后相同)、alpha 已并入
            ["delta", "gamma"],  # gamma 已并入
        ],
    )
    assert result == ["alpha", "beta", "gamma", "delta"]


# ─── base 自身含重复(契约防御行为) ──────────────────────────────────────────


def test_base_internal_duplicates_kept_as_is_per_contract() -> None:
    """base 内部已有重复 -> 原样保留,不做额外去重。

    契约行为说明:契约只规定「保留 base_labels 原顺序原样作为基础」,strip/
    去重/超长过滤均针对 extra_lists 遍历阶段的标签;base 的去重清洗不是本函数
    职责(如有需要应由调用方在上游保证),此处按契约钉死原样透传。
    """
    result = merge_user_labels(["dup", "solo", "dup"], [["extra"]])
    assert result == ["dup", "solo", "dup", "extra"]


# ─── serialize_scan_result(异步方案 2026-12-24-duplicate-scan-async-job.md §4.5;契约与并行实现包定死)──
# 产出与 routers/projects.DuplicateScanOut 字段同构的纯 dict:uuid -> str、datetime -> .isoformat(),
# 嵌套 groups(keep/remove)/failed_assets 键名逐字对齐路由层模型,统计三键与 groups 派生一致,
# 状态无关(state/progress/error 壳由 worker 包)。镜像模型仅作 model_validate 往返,不 import
# routers/projects 本尊(会拖起整 app,破坏本文件「无容器可跑」红线)。

_PROJECT_ID = "5dc6a713-08d9-4c94-9334-089b0720828b"  # 异步方案 §1 prod 实证案例同款
_DEFAULT_TS = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _asset_id(n: int) -> str:  # 第 n 号稳定 asset UUID 字面量(确定性,断言可直接对字面量比对)
    return f"00000000-0000-0000-0000-{n:012d}"


def _dup_item(
    n: int, filename: str, *, created_at: datetime | None = None,
    content_type: str | None = "image/jpeg", user_labels: list[str] | None = None,
    notes: str | None = None, is_sensitive: bool = False, folder_path: str = "A",
) -> DuplicateAssetItem:
    """构造组内文件明细;只覆写关心的字段,其余走稳定默认(size 固定 100)。"""
    return DuplicateAssetItem(  # 按字段声明顺序传参
        uuid.UUID(_asset_id(n)), uuid.UUID(_asset_id(900)), folder_path, filename,
        100, content_type, created_at or _DEFAULT_TS, list(user_labels or []),
        notes, is_sensitive,
    )


def _dup_group(
    content_hash: str, keep: DuplicateAssetItem, remove: list[DuplicateAssetItem], *,
    merged_labels: list[str] | None = None,
) -> DuplicateGroup:
    """构造单个重复组;reclaimable_bytes 默认按 keep.size_bytes * len(remove) 派生。"""
    return DuplicateGroup(  # 按字段声明顺序传参
        content_hash, keep.size_bytes, keep, list(remove),
        list(merged_labels or []), keep.size_bytes * len(remove),
    )


class _MirrorAssetItem(BaseModel):
    """镜像 routers/projects.DuplicateAssetItem 字段(异步方案 §4.5 逐字对齐)。"""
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


class _MirrorGroupOut(BaseModel):
    """镜像 routers/projects.DuplicateGroupOut 字段。"""
    content_hash: str
    size_bytes: int
    keep: _MirrorAssetItem
    remove: list[_MirrorAssetItem]
    merged_labels: list[str]
    reclaimable_bytes: int


class _MirrorFailedItemOut(BaseModel):
    """镜像 routers/projects.DuplicateFailedItemOut 字段。"""
    asset_id: str
    filename: str
    reason: str


class _MirrorScanOut(BaseModel):
    """镜像 routers/projects.DuplicateScanOut,等价复现状态端点 model_validate(result) 行为。"""
    project_id: uuid.UUID
    total_active_files: int
    candidate_files: int
    hashed_now_count: int
    duplicate_group_count: int
    duplicate_file_count: int
    reclaimable_bytes: int
    groups: list[_MirrorGroupOut]
    failed_assets: list[_MirrorFailedItemOut]


def test_serialize_scan_result_empty_result_skeleton() -> None:
    """空结果(无组无失败)-> 九键骨架正确:统计三键全 0、两个列表为空、uuid 已 str 化。"""
    result = DuplicateScanResult(
        project_id=uuid.UUID(_PROJECT_ID), total_active_files=13_294,
        candidate_files=0, hashed_now_count=0, groups=[],
    )
    data = serialize_scan_result(result)
    assert set(data) == {
        "project_id", "total_active_files", "candidate_files", "hashed_now_count",
        "duplicate_group_count", "duplicate_file_count", "reclaimable_bytes",
        "groups", "failed_assets",
    }
    assert isinstance(data["project_id"], str)  # uuid -> str
    assert data["project_id"] == _PROJECT_ID
    assert data["total_active_files"] == 13_294
    assert data["candidate_files"] == data["hashed_now_count"] == 0
    assert data["duplicate_group_count"] == data["duplicate_file_count"] == 0  # 空组派生
    assert data["reclaimable_bytes"] == 0
    assert data["groups"] == []
    assert data["failed_assets"] == []


def test_serialize_scan_result_single_group_field_by_field() -> None:
    """单组(keep + 2 remove + merged_labels + reclaimable)-> 嵌套键名与 DuplicateScanOut 同构。"""
    keep = _dup_item(1, "a.jpg", created_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC), user_labels=["t0"])
    remove1 = _dup_item(
        2, "b.jpg", created_at=datetime(2026, 1, 2, 9, 30, tzinfo=UTC), user_labels=["t1", "t2"], notes="客户原图")
    remove2 = _dup_item(
        3, "c.jpg", created_at=datetime(2026, 1, 3, 10, 0, tzinfo=UTC), content_type=None,
        is_sensitive=True, folder_path="B")
    result = DuplicateScanResult(
        project_id=uuid.UUID(_PROJECT_ID), total_active_files=3,
        candidate_files=3, hashed_now_count=3,
        groups=[_dup_group("ab" * 32, keep, [remove1, remove2], merged_labels=["t0", "t1", "t2", "t3"])],
    )
    data = serialize_scan_result(result)
    # 产物必须整体 JSON 可序列化(§4.1 状态键 value 为 JSON 字符串,worker 直写)
    assert json.dumps(data, ensure_ascii=False)
    assert data["project_id"] == _PROJECT_ID
    assert data["total_active_files"] == 3
    assert data["candidate_files"] == 3
    assert data["hashed_now_count"] == 3

    (group,) = data["groups"]
    assert set(group) == {"content_hash", "size_bytes", "keep", "remove", "merged_labels", "reclaimable_bytes"}
    assert group["content_hash"] == "ab" * 32
    assert group["size_bytes"] == 100
    assert group["merged_labels"] == ["t0", "t1", "t2", "t3"]
    assert group["reclaimable_bytes"] == 200

    kept = group["keep"]
    assert set(kept) == {
        "id", "folder_id", "folder_path", "filename", "size_bytes",
        "content_type", "created_at", "user_labels", "notes", "is_sensitive",
    }
    assert isinstance(kept["id"], str)  # uuid -> str
    assert kept["id"] == _asset_id(1)
    assert kept["folder_id"] == _asset_id(900)
    assert kept["folder_path"] == "A"
    assert kept["filename"] == "a.jpg"
    assert kept["size_bytes"] == 100
    assert kept["content_type"] == "image/jpeg"
    assert kept["created_at"] == "2026-01-01T08:00:00+00:00"  # datetime -> isoformat 字符串
    assert kept["user_labels"] == ["t0"]
    assert kept["notes"] is None
    assert kept["is_sensitive"] is False

    assert [item["id"] for item in group["remove"]] == [_asset_id(2), _asset_id(3)]  # remove 保序
    assert group["remove"][0]["created_at"] == "2026-01-02T09:30:00+00:00"
    assert group["remove"][0]["notes"] == "客户原图"
    assert group["remove"][1]["content_type"] is None  # None 直通不变形
    assert group["remove"][1]["is_sensitive"] is True


def test_serialize_scan_result_failed_assets_shape() -> None:
    """failed_assets 逐条映射为 {asset_id, filename, reason} 纯 dict 且保序。"""
    result = DuplicateScanResult(
        project_id=uuid.UUID(_PROJECT_ID), total_active_files=5,
        candidate_files=2, hashed_now_count=0, groups=[],
        failed_assets=[
            DuplicateFailedItem(asset_id=_asset_id(1), filename="big.mp4", reason="hash_read_failed"),
            DuplicateFailedItem(asset_id=_asset_id(2), filename="gone.jpg", reason="object_missing"),
        ],
    )
    data = serialize_scan_result(result)
    assert data["failed_assets"] == [
        {"asset_id": _asset_id(1), "filename": "big.mp4", "reason": "hash_read_failed"},
        {"asset_id": _asset_id(2), "filename": "gone.jpg", "reason": "object_missing"},
    ]
    # 失败件不影响组统计(仍为空组派生值)
    assert data["duplicate_group_count"] == data["duplicate_file_count"] == 0


def test_serialize_scan_result_stats_derive_from_groups() -> None:
    """统计三键与 groups 派生一致:组数=len、待删数=各组 remove 求和、字节=各组 reclaimable 求和。"""
    group1 = _dup_group("ab" * 32, _dup_item(1, "a.jpg"), [_dup_item(2, "b.jpg"), _dup_item(3, "c.jpg")])
    group2 = _dup_group("cd" * 32, _dup_item(4, "d.jpg"), [_dup_item(5, "e.jpg")])
    result = DuplicateScanResult(
        project_id=uuid.UUID(_PROJECT_ID), total_active_files=5,
        candidate_files=5, hashed_now_count=5, groups=[group1, group2],
    )
    data = serialize_scan_result(result)
    assert data["duplicate_group_count"] == len(data["groups"]) == 2
    assert data["duplicate_file_count"] == sum(len(g["remove"]) for g in data["groups"]) == 3
    assert data["reclaimable_bytes"] == sum(g["reclaimable_bytes"] for g in data["groups"]) == 300


def test_serialize_scan_result_roundtrip_through_scan_out_mirror() -> None:
    """serialize 产物可被 DuplicateScanOut 同构镜像模型 model_validate 往返(str 校验回 UUID/datetime)。"""
    keep = _dup_item(1, "a.jpg", created_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC), user_labels=["t0"])
    remove = _dup_item(2, "b.jpg", created_at=datetime(2026, 1, 2, 9, 0, tzinfo=UTC))
    result = DuplicateScanResult(
        project_id=uuid.UUID(_PROJECT_ID), total_active_files=2,
        candidate_files=2, hashed_now_count=2,
        groups=[_dup_group("ab" * 32, keep, [remove], merged_labels=["t0"])],
        failed_assets=[DuplicateFailedItem(asset_id=_asset_id(3), filename="x.mp4", reason="read_failed")],
    )
    parsed = _MirrorScanOut.model_validate(serialize_scan_result(result))
    assert isinstance(parsed.project_id, uuid.UUID)  # str 被 pydantic 校验回 UUID
    assert parsed.project_id == uuid.UUID(_PROJECT_ID)
    assert parsed.duplicate_group_count == parsed.duplicate_file_count == 1
    assert parsed.reclaimable_bytes == 100
    assert isinstance(parsed.groups[0].keep.created_at, datetime)  # isoformat 校验回 datetime
    assert parsed.groups[0].keep.created_at == keep.created_at
    assert parsed.groups[0].keep.id == keep.id
    assert parsed.groups[0].remove[0].filename == "b.jpg"
    assert parsed.groups[0].merged_labels == ["t0"]
    assert parsed.failed_assets[0].asset_id == _asset_id(3)
