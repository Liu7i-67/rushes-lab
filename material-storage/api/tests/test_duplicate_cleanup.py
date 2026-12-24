"""项目重复文件清理纯函数单测(docs/qdev/2026-12-24-project-duplicate-cleanup.md §5.5)。

只测 `app.services.duplicate_cleanup.merge_user_labels` 的纯函数契约,不依赖
DB / MinIO / OpenFGA / Redis,开发机直接 `uv run pytest
tests/test_duplicate_cleanup.py` 即可跑(无容器环境也可)。集成级(容器)用例
不写代码,以结构化清单形式附在本 docstring 末尾,供 shserver / hh2 dev 验证机
人工或容器执行时对照。

merge_user_labels 契约(2026-12-24 方案 §5.5 第 2 条,与并行实现包定死):
  - 签名: merge_user_labels(base_labels: list[str], extra_lists: list[list[str]]) -> list[str]
  - base_labels 原顺序原样保留作为基础(不做额外去重);
  - 按顺序遍历 extra_lists 中每个标签列表、每个标签;
  - 标签 strip() 后为空 -> 跳过;
  - strip() 后长度 > 64 -> 跳过(不截断,保 ARRAY(String(64)) 约束不破);
  - 未在结果中出现过的才追加(去重保序)。

────────────────────────────────────────────────────────────────────────
集成级结构化用例清单(方案 §9.1 第 2-5 条转结构化用例;注释形式,无代码)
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
"""
from __future__ import annotations

from app.services.duplicate_cleanup import merge_user_labels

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
