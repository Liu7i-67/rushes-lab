"""push_device_tokens 推送设备 token 表 — iOS APNs 系统推送(迁移 0026)

Revision ID: 20261204_0026
Revises: 20261203_0025
Create Date: 2026-12-04

需求:iOS APNs 系统推送(2026-12-04 方案 §表设计)。新建 push_device_tokens:
一行 = 一台设备的一次注册(App 登录后上报 device token);发送侧
app/services/push_apns.py 按 user_id + platform='ios' 扇出,best-effort
不抛(未配置 APNs 凭证时全链路 no-op)。

- platform String(16):本期应用层只放 'ios',列宽留厂商扩展(如 android/fcm);
- token String(256):APNs device token hex 实际 64 字节(128 hex),上限宽松
  留余量给厂商格式(router 层 pydantic 同口径 1..256);
- 唯一约束**显式 UniqueConstraint** uq_push_device_tokens_platform_token
  (platform, token) —— 照 0025 钉子:列定义 unique=True 只发普通 ALTER
  不渲染 UNIQUE;同设备重装 / 重登走 upsert(幂等),updated_at 即最后上报;
  sandbox 与 production 的 device token 不同,混存无碍(env 开关
  apns_use_sandbox 隔离发送,失效 token 由 410 响应清理);
- Index ix_push_device_tokens_user_id(user_id)—— 通知扇出按 user_id 查
  设备是热路径(照 notifications.user_id 同款);
- 存量数据迁移:无(新表);downgrade = drop_table 即弃全部设备注册
  (App 重登即重新上报,零成本,照 0019「纯偏好数据」写法);
- 纯增量迁移:旧代码(0025 head)不认识新表,与新 schema 兼容共存,
  回滚无须 downgrade(先回代码即可)。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261204_0026"
down_revision: str | Sequence[str] | None = "20261203_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "push_device_tokens",
        # UUID PK 无 server_default:应用侧 default=uuid.uuid4(照 0025 写法)
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("token", sa.String(256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "platform", "token", name="uq_push_device_tokens_platform_token",
        ),
    )
    op.create_index("ix_push_device_tokens_user_id", "push_device_tokens", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_push_device_tokens_user_id", table_name="push_device_tokens")
    op.drop_table("push_device_tokens")
