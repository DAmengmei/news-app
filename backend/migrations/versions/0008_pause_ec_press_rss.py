"""pause the EC Press Corner source after the controlled pilot found no static body

Revision ID: 0008_pause_ec_press_rss
Revises: 0007_approved_pilot_sources
Create Date: 2026-12-27

负责人于 2026-12-27 决定暂停 ec_press_rss 抓取，等待官方内容接口或受控渲染
方案后再重新审批启用。该迁移只停止抓取，不删除已记录的许可矩阵与审计数据。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_pause_ec_press_rss"
down_revision: Union[str, None] = "0007_approved_pilot_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE sources SET status = 'disabled', allow_fetch = false, "
            "updated_at = now() WHERE code = 'ec_press_rss'"
        )
    )


def downgrade() -> None:
    # 仅恢复数据库中的审批状态；重新抓取仍须负责人再次确认。
    op.execute(
        sa.text(
            "UPDATE sources SET status = 'active', allow_fetch = true, "
            "updated_at = now() WHERE code = 'ec_press_rss'"
        )
    )
