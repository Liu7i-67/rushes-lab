"""folders 全局搜索索引(pg_trgm GIN + parent_folder_id B-tree)— 迁移 0027

Revision ID: 20261210_0027
Revises: 20261204_0026
Create Date: 2026-12-10

需求:PC 端全局文件夹搜索 + 网盘化项目详情页(2026-12-10 方案 §5.1 第 1 条 / §7 Step 1)。
- ix_folder_name_trgm:folders.name 的 GIN trgm 索引,支撑 GET /api/v1/folders/search
  的 ILIKE 模糊子串(与 assets.filename/notes 同款;assets 侧先例见迁移 0006/0007);
- ix_folder_parent_folder_id:parent_folder_id B-tree,加速子树展开(BFS)与
  向上回溯(WITH RECURSIVE CTE)两类路径查询(folders 此前无该列索引);
- pg_trgm 扩展已由 0006 首建;此处 IF NOT EXISTS 幂等兜底(0007 同款写法)。

向后兼容:纯增量索引迁移,旧代码与新 schema 完全兼容;回滚代码无须执行
downgrade(索引保留对旧代码透明无害,如需彻底清理可 downgrade 20261204_0026)。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261210_0027"
down_revision: str | Sequence[str] | None = "20261204_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_index(
        "ix_folder_name_trgm", "folders", ["name"],
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.create_index("ix_folder_parent_folder_id", "folders", ["parent_folder_id"])


def downgrade() -> None:
    op.drop_index("ix_folder_parent_folder_id", table_name="folders")
    op.drop_index("ix_folder_name_trgm", table_name="folders")
