"""DB schema smoke test — Phase B-2。

不连真实 DB,只 verify model 定义有效(metadata create / drop OK)。
集成 test 需要起 PG + 跑 migration,留 Phase B-3 CI。
"""

from app.db.tables import (
    Asset,
    AuditEvent,
    BaiduBackupTask,
    BaiduBackupTaskFile,
    BaiduBinding,
    Base,
    Folder,
    PersonalAccessToken,
    SystemFlag,
    User,
)


def test_all_tables_in_metadata() -> None:
    table_names = {t.name for t in Base.metadata.tables.values()}
    assert table_names == {
        "organizations",
        "users",
        "projects",
        "folders",
        "assets",
        "audit_events",
        "approvals",
        "request_link_tokens",
        "groups",
        "group_memberships",
        # 0019:用户↔项目置顶(用户私有偏好;照 group_memberships 复合主键风格)
        "user_project_pins",
        "notifications",
        "project_grant_templates",
        "project_grant_template_items",
        "project_folder_templates",
        "project_folder_template_entries",
        "baidu_bindings",
        "baidu_backup_tasks",
        "baidu_backup_task_files",
        # 0020:MCP 素材服务(PAT + 系统配置 KV)
        "personal_access_tokens",
        "system_flags",
        # 0021:用户模块组级授权(组对组关系落 DB 不进 FGA,D2)
        "user_create_grants",
        # 0023:用户级偏好(设置页「默认收拢全部文件夹」;JSONB 存已知键全集)
        "user_prefs",
        # 0025:项目订阅(上传提醒)/ 0026:iOS 推送设备 token —— 两迁移落地时
        # 未同步本断言(基线即红,2026-12-10 folder-search 周期补齐;只增不改)
        "project_subscriptions",
        "push_device_tokens",
    }


def test_asset_unique_constraint() -> None:
    """asset 表必须有 (bucket, key, version) 唯一约束。"""
    constraints = {c.name for c in Asset.__table__.constraints}
    assert "uq_asset_minio_object_version" in constraints


def test_asset_size_bytes_is_bigint() -> None:
    """size_bytes 必须显式 BigInteger(对齐 migration 0001 的 bigint 列)。

    裸 Mapped[int] 会被推导成 Integer:>2.1GB 资产的 INSERT 参数按 int4 编码,
    asyncpg 直接 OverflowError(普通上传与百度导入同命中)。
    """
    from sqlalchemy import BigInteger

    col = Asset.__table__.c.size_bytes
    assert isinstance(col.type, BigInteger), f"size_bytes 列类型应为 BIGINT,实际 {col.type}"


def test_folder_unique_constraint() -> None:
    constraints = {c.name for c in Folder.__table__.constraints}
    assert "uq_folder_project_prefix" in constraints


def test_folder_search_indices() -> None:
    """全局文件夹搜索两枚索引(迁移 2026_12_10_0027,2026-12-10 方案 §5.1 第 1 条)。

    - ix_folder_name_trgm:name 的 GIN trgm(ILIKE 模糊子串,assets 侧 0006/0007
      同款 gin_trgm_ops);模型元数据须与迁移同步声明,防模型/DB 漂移。
    - ix_folder_parent_folder_id:parent_folder_id B-tree,加速子树 BFS 展开与
      WITH RECURSIVE 向上回溯。
    """
    indices = {i.name: i for i in Folder.__table__.indexes}
    assert "ix_folder_name_trgm" in indices
    assert "ix_folder_parent_folder_id" in indices
    trgm = indices["ix_folder_name_trgm"]
    assert trgm.dialect_options["postgresql"]["using"] == "gin"
    assert trgm.dialect_options["postgresql"]["ops"] == {"name": "gin_trgm_ops"}
    assert [c.name for c in trgm.columns] == ["name"]
    p_idx = indices["ix_folder_parent_folder_id"]
    assert [c.name for c in p_idx.columns] == ["parent_folder_id"]


def test_audit_event_indices() -> None:
    """audit_events 必须有 event_type + time 复合索引与 event_time 单列索引。"""
    indices = {idx.name for idx in AuditEvent.__table__.indexes}
    assert "ix_audit_event_type_time" in indices
    assert "ix_audit_actor_time" in indices
    assert "ix_audit_event_time" in indices


# ─── MCP 素材服务(migration 20261031_0020)────────────────────────────────────


def test_audit_event_auth_columns() -> None:
    """D4:audit_events 加 auth_method / auth_token_id 两列(nullable,存量行为 NULL)。

    auth_token_id 的 FK 必须 SET NULL(照审计列惯例:不能 CASCADE/RESTRICT),
    且首版就建索引(删用户级联删 PAT 时 SET NULL 会全表扫 audit_events)。
    """
    cols = AuditEvent.__table__.c
    assert "auth_method" in cols
    assert "auth_token_id" in cols
    assert cols.auth_method.nullable is True
    assert cols.auth_method.type.length == 16
    assert cols.auth_token_id.nullable is True
    fks = {fk.parent.name: fk for fk in AuditEvent.__table__.foreign_keys}
    assert fks["auth_token_id"].ondelete == "SET NULL"
    assert fks["auth_token_id"].target_fullname == "personal_access_tokens.id"
    assert "ix_audit_auth_token_id" in {i.name for i in AuditEvent.__table__.indexes}


def test_personal_access_token_schema() -> None:
    """D2/D3:PAT 表 —— token_hash 唯一(64)、token_prefix 16、user_id 索引 + CASCADE。"""
    cols = PersonalAccessToken.__table__.c
    assert cols.token_hash.type.length == 64
    assert cols.token_hash.nullable is False
    assert cols.token_prefix.type.length == 16
    assert cols.name.type.length == 128
    assert cols.expires_at.nullable is False
    assert cols.last_used_at.nullable is True
    assert cols.revoked_at.nullable is True
    constraints = {c.name for c in PersonalAccessToken.__table__.constraints}
    assert "uq_pat_token_hash" in constraints
    assert "ix_personal_access_tokens_user_id" in {
        i.name for i in PersonalAccessToken.__table__.indexes
    }
    fks = {fk.parent.name: fk for fk in PersonalAccessToken.__table__.foreign_keys}
    assert fks["user_id"].ondelete == "CASCADE"


def test_system_flags_schema() -> None:
    """D5/迁移 0020:system_flags(key PK + JSONB NOT NULL + TimestampMixin)。"""
    from sqlalchemy.dialects.postgresql import JSONB

    cols = SystemFlag.__table__.c
    assert cols.key.primary_key is True
    assert cols.key.type.length == 64
    assert isinstance(cols.value.type, JSONB)
    assert cols.value.nullable is False
    assert {"created_at", "updated_at", "key", "value"} == set(cols.keys())


def test_user_open_id_unique() -> None:
    """飞书 open_id 唯一但可空(#150:本地新用户无飞书身份;ADR-0007 后保留只读历史对照)。"""
    col = User.__table__.c.feishu_open_id
    assert col.unique is True
    assert col.nullable is True


def test_user_oidc_sub_column() -> None:
    """通用 OIDC 登录身份键(#154:nullable + unique + index,未配置 provider 时全 NULL)。"""
    col = User.__table__.c.oidc_sub
    assert col.nullable is True
    assert col.unique is True
    assert {i.name for i in User.__table__.indexes} >= {"ix_users_oidc_sub"}


def test_user_username_column() -> None:
    """本地登录名列(#150:唯一 + 可空 + 索引;老飞书用户为 NULL)。"""
    col = User.__table__.c.username
    assert col.unique is True
    assert col.nullable is True
    assert {i.name for i in User.__table__.indexes} >= {"ix_users_username"}


def test_user_phone_column_and_unique_constraint() -> None:
    """手机绑定列(迁移 0024,方案 §4.1):nullable varchar(20)+ 显式唯一约束。

    唯一性用 UniqueConstraint 而非列定义 unique=True(0008/0010 前科:列定义只发
    普通 ALTER 不渲染 UNIQUE),与迁移 uq_users_phone 对齐防模型/DB 漂移;且不用
    unique index —— 下方 live db 的 pg_constraint contype='u' 防假绿断言只覆盖
    constraint,不覆盖 index。
    """
    from sqlalchemy import String

    col = User.__table__.c.phone
    assert isinstance(col.type, String), f"phone 列类型应为 VARCHAR,实际 {col.type}"
    assert col.type.length == 20
    assert col.nullable is True
    constraints = {c.name for c in User.__table__.constraints}
    assert "uq_users_phone" in constraints, (
        f"users 表必须显式定义 uq_users_phone UniqueConstraint,实际: {constraints}"
    )
    # 列定义不得走 unique=True / unique index 路线(见上)
    assert col.unique is not True
    assert "uq_users_phone" not in {i.name for i in User.__table__.indexes}


# ─── 百度网盘备份三表(方案 §4,migration 20261008_0013)────────────────────────


def test_baidu_binding_unique_user() -> None:
    """每 user 至多一条绑定(方案 §4:unique — one binding per user)。"""
    constraints = {c.name for c in BaiduBinding.__table__.constraints}
    assert "uq_baidu_binding_user" in constraints
    col = BaiduBinding.__table__.c.baidu_uid
    assert col.nullable is False  # NOT NULL 防线:uinfo 失败 → 绑定整体失败


def test_baidu_task_running_unique_index_absent() -> None:
    """uq_baidu_task_running 必须已从模型元数据删除(会员同绑定 3 路并发,迁移 0022/R12)。

    原「同绑定 running 唯一兜底」(并发方案 §2.2 第 2 条)随 2026-11-18 会员 3 路
    并发方案移除:partial 唯一谓词只能引用本表行内列、无法表达 vip 维度,保留即
    钉死会员 1 路 —— belt 职责移交参数化准入门控(会员 ≤ vip_par、非会员恒 1,
    设计正本 §3.2/D8);迁移 0022 删实库索引,模型元数据同步删该 Index。
    原 uq_baidu_task_active(全活动唯一)已随迁移 0017 删除,一并守防。
    """
    indices = {i.name: i for i in BaiduBackupTask.__table__.indexes}
    assert "uq_baidu_task_active" not in indices, (
        "旧全活动唯一索引必须已删(并发方案 §2.2 第 1 条,否则第二个任务建不出来)"
    )
    assert "uq_baidu_task_running" not in indices, (
        "running-only 唯一兜底必须已删(会员同绑定 3 路并发,迁移 0022;"
        "同绑定 running 数上限的唯一防线 = 参数化准入门控,D8)"
    )


def test_baidu_task_active_binding_index_predicate_matches_active_statuses() -> None:
    """idx_baidu_task_active_binding(非唯一 partial 准入索引,§2.2 第 3 条)的
    partial 谓词状态集与 ACTIVE_STATUSES 常量严格一致(T7 谓词漂移断言)。

    防回归:任一侧增删活动状态(如新增状态机档位)而另一侧未跟 → 准入查询漏行
    (该状态的活动任务不参与准入/接管),出现「应用层放行、索引不覆盖」的并发窗口。
    """
    import re

    from app.services.baidu_backup import ACTIVE_STATUSES

    indices = {i.name: i for i in BaiduBackupTask.__table__.indexes}
    idx = indices["idx_baidu_task_active_binding"]
    assert idx.unique is False, "准入查询索引必须为非唯一 partial(§2.2 第 3 条)"
    assert [c.name for c in idx.columns] == ["binding_id"]
    where_sql = str(idx.dialect_options["postgresql"]["where"])
    statuses_in_predicate = set(re.findall(r"'([a-z_]+)'", where_sql))
    assert statuses_in_predicate == set(ACTIVE_STATUSES), (
        f"idx_baidu_task_active_binding 谓词 {sorted(statuses_in_predicate)} 与 "
        f"ACTIVE_STATUSES {sorted(ACTIVE_STATUSES)} 不一致"
    )


def test_baidu_binding_vip_type_column() -> None:
    """vip_type 分道数据源列(并发方案 §2.2 第 4 条/§3.1/T7):smallint NULL。

    NULL=未知,按非会员处理(保守归类保护会员槽位,D9);随 bind/重授权/任务
    创建/复活 best-effort 回填,不做批量回灌。
    """
    from sqlalchemy import SmallInteger

    col = BaiduBinding.__table__.c.vip_type
    assert col.nullable is True
    assert isinstance(col.type, SmallInteger), f"vip_type 列类型应为 SMALLINT,实际 {col.type}"


def test_baidu_task_file_relpath_unique() -> None:
    """manifest 唯一键绑 (task_id, rel_path)(方案 §4:绑 rel_path 不绑 source_path)。"""
    constraints = {c.name for c in BaiduBackupTaskFile.__table__.constraints}
    assert "uq_baidu_task_file_relpath" in constraints


def test_baidu_task_file_fk_ondelete() -> None:
    """FK ondelete 照方案 §4:task_id→CASCADE;asset_id/target_folder_id→SET NULL。"""
    fks = {fk.parent.name: fk for fk in BaiduBackupTaskFile.__table__.foreign_keys}
    assert fks["task_id"].ondelete == "CASCADE"
    assert fks["asset_id"].ondelete == "SET NULL"
    assert fks["target_folder_id"].ondelete == "SET NULL"
    task_fks = {fk.parent.name: fk for fk in BaiduBackupTask.__table__.foreign_keys}
    assert task_fks["user_id"].ondelete == "RESTRICT"
    assert task_fks["binding_id"].ondelete == "RESTRICT"
    assert task_fks["project_id"].ondelete == "RESTRICT"
    assert task_fks["target_folder_id"].ondelete == "SET NULL"


def test_baidu_task_file_reserved_key_column() -> None:
    """F2b 预定 key 列(migration 20261009_0014):nullable varchar(1024)。

    NULL=未预定走 canonical key;不复用 minio_key(断点续传会话寻址语义)。
    """
    from sqlalchemy import String

    col = BaiduBackupTaskFile.__table__.c.reserved_key
    assert col.nullable is True
    assert isinstance(col.type, String)
    assert col.type.length == 1024


def test_baidu_task_create_same_name_folder_column() -> None:
    """同名夹开关列(migration 20261118_0021,需求 F12):boolean NOT NULL DEFAULT false。

    存量任务行由 DEFAULT 归 false = 现状行为(零数据迁移);ORM default=False 与
    server_default 双侧一致(创建归一/worker 落点均按任务行值驱动,docs/qdev/
    2026-11-18-baidu-backup-same-name-folder.md §6)。
    """
    from sqlalchemy import Boolean

    col = BaiduBackupTask.__table__.c.create_same_name_folder
    assert isinstance(col.type, Boolean), \
        f"create_same_name_folder 列类型应为 BOOLEAN,实际 {col.type}"
    assert col.nullable is False
    assert col.default is not None and col.default.arg is False, "ORM default=False"
    assert col.server_default is not None, "必须有 server_default(存量行归 false)"
    assert str(col.server_default.arg).lower() == "false"


# ─── 数据库层唯一约束(F3,容器测试)────────────────────────────────────────────
async def test_live_db_unique_constraints_on_local_identity() -> None:
    """F3:username / oidc_sub / phone 的 UNIQUE 必须真实存在于数据库层。

    migration 0008/0010 的 `op.add_column(unique=True)` 不渲染 UNIQUE,
    ix_users_username / ix_users_oidc_sub 只是普通 btree —— 上面 ORM 元数据断言
    是假绿。0009 迁移补了 uq_users_username / uq_users_oidc_sub;0024 按同一钉子
    显式建 uq_users_phone(手机绑定/短信找回密码,方案 §4),一并并入本断言。
    这里直接查 pg_constraint 验证(contype='u' 只覆盖 unique constraint,
    不覆盖 unique index —— 0024 因此用 constraint 而非 index)。
    需要可连的 PG(容器测试,待 docker);本机无 DB 自动 skip。
    """
    import pytest
    from sqlalchemy import text

    from app.db.session import get_sessionmaker

    try:
        async with get_sessionmaker()() as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT conname FROM pg_constraint"
                            " WHERE conrelid = 'users'::regclass AND contype = 'u'"
                        )
                    )
                )
                .scalars()
                .all()
            )
    except Exception as e:  # 环境不可用 → skip(连接拒绝 / 无 docker 等)
        pytest.skip(f"需要可连的 PG(容器测试,待 docker): {e}")
    uniques = set(rows)
    assert "uq_users_username" in uniques, f"缺 uq_users_username,实际: {uniques}"
    assert "uq_users_oidc_sub" in uniques, f"缺 uq_users_oidc_sub,实际: {uniques}"
    assert "uq_users_phone" in uniques, f"缺 uq_users_phone(迁移 0024),实际: {uniques}"
