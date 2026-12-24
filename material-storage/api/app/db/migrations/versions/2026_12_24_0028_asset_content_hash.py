"""assets 加 content_hash 列 + B-tree 索引 — 项目重复文件检测与清理(迁移 0028)

Revision ID: 20261224_0028
Revises: 20261210_0027
Create Date: 2026-12-24

需求:`docs/qdev/2026-12-24-project-duplicate-cleanup.md` §5.2(Step 1)。

- assets.content_hash VARCHAR(64) NULL:文件内容 SHA-256 hex(固定 64 字符)缓存,
  检测时按 size_bytes 候选组懒计算并回写;不在 complete_upload / 百度导入主链路
  同步算哈希(避免大视频上传完成超时)。etag 因分片上传是「各分片 MD5 再 MD5 +
  -分片数」语义,与单段上传不同,不可用于判重(baidu_backup.py 已有说明)。
- ix_asset_content_hash:content_hash 普通 B-tree 索引,加速检测阶段按哈希聚合
  分组(与 ix_asset_filename 同款写法)。

向后兼容:纯增量可空列,存量行 content_hash 均为 NULL,旧代码无需 downgrade
即可与新 schema 完全兼容;回滚代码无须执行 alembic downgrade(如需彻底移除,
再 downgrade 20261210_0027)。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261224_0028"
down_revision: str | Sequence[str] | None = "20261210_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assets", sa.Column("content_hash", sa.String(length=64), nullable=True)
    )
    op.create_index("ix_asset_content_hash", "assets", ["content_hash"])


def downgrade() -> None:
    op.drop_index("ix_asset_content_hash", table_name="assets")
    op.drop_column("assets", "content_hash")
