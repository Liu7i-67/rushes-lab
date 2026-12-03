"""project_subscriptions 项目订阅表 — 上传提醒(迁移 0025)

Revision ID: 20261203_0025
Revises: 20261120_0024
Create Date: 2026-12-03

需求:`docs/qdev/2026-12-03-project-subscription-notify.md`(§4)。
新建 project_subscriptions:一行 = (user, project) 的一次订阅(方案 D2,
批量创建按项目拆多行);channels ARRAY(String(16)) NOT NULL DEFAULT '{}'
(枚举 app/wecom,取值应用层校验);wecom_webhook TEXT NULLABLE;
created_at / updated_at server_default now()(TimestampMixin 对齐)。

- 唯一约束**显式 UniqueConstraint** uq_project_subscriptions_user_project
  (user_id, project_id) 防重 —— 照 0024 钉子:列定义 unique=True 只发普通
  ALTER 不渲染 UNIQUE,且 test_db_schema 的 pg_constraint contype='u' 防假绿
  断言只覆盖 constraint(PG 唯一约束自带背书索引,查询语义等价);
- Index ix_project_subscriptions_project_id(project_id)—— 上传触发按
  project_id 查订阅是热路径(方案 §4);
- 存量数据迁移:无(新表);downgrade = drop_table 即弃全部订阅
  (用户可零成本重订,照 0019「纯偏好数据」写法);
- 纯增量迁移:旧代码(0024 head)不认识新表,与新 schema 兼容共存,
  回滚无须 downgrade(先回代码即可)。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261203_0025"
down_revision: str | Sequence[str] | None = "20261120_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "project_subscriptions",
        # UUID PK 无 server_default:应用侧 default=uuid.uuid4(照 0020 PAT 表写法)
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channels", postgresql.ARRAY(sa.String(16)), nullable=False,
                  server_default=sa.text("'{}'")),
        sa.Column("wecom_webhook", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "user_id", "project_id", name="uq_project_subscriptions_user_project",
        ),
    )
    op.create_index(
        "ix_project_subscriptions_project_id", "project_subscriptions", ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_subscriptions_project_id", table_name="project_subscriptions")
    op.drop_table("project_subscriptions")
