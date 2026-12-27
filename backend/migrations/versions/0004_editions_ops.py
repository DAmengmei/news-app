"""Personal editions, deliveries, jobs, cost ledger, health logs and tombstones

Revision ID: 0004_editions_ops
Revises: 0003_members
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0004_editions_ops'
down_revision: Union[str, None] = '0003_members'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('user_editions',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('local_date', sa.Date(), nullable=False),
    sa.Column('slot', sa.String(length=10), nullable=False),
    sa.Column('cutoff_utc', sa.DateTime(timezone=True), nullable=False),
    sa.Column('preference_version', sa.Integer(), nullable=False),
    sa.Column('edition_status', sa.String(length=16), nullable=False),
    sa.Column('item_count', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("edition_status IN ('ready', 'empty', 'partial_delay')", name='ck_user_editions_status'),
    sa.CheckConstraint("slot IN ('morning', 'noon', 'evening')", name='ck_user_editions_slot'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'local_date', 'slot', name='uq_user_editions_user_date_slot')
    )
    op.create_table('edition_items',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('edition_id', sa.BigInteger(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('event_version_id', sa.BigInteger(), nullable=False),
    sa.Column('rank_no', sa.SmallInteger(), nullable=False),
    sa.Column('total_score', sa.Numeric(precision=5, scale=1), nullable=False),
    sa.Column('score_breakdown', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('reason_text', sa.String(length=160), nullable=False),
    sa.Column('reason_targets', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('is_fallback_hot', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['edition_id'], ['user_editions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ),
    sa.ForeignKeyConstraint(['event_version_id'], ['event_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('edition_id', 'event_id', name='uq_edition_items_edition_event')
    )
    op.create_table('user_event_deliveries',
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('event_version_id', sa.BigInteger(), nullable=False),
    sa.Column('first_edition_id', sa.BigInteger(), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['event_version_id'], ['event_versions.id'], ),
    sa.ForeignKeyConstraint(['first_edition_id'], ['user_editions.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'event_version_id')
    )
    op.create_table('user_correction_notices',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('new_event_version_id', sa.BigInteger(), nullable=False),
    sa.Column('edition_id', sa.BigInteger(), nullable=True),
    sa.Column('notice_text', sa.String(length=240), nullable=False),
    sa.Column('is_major', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['edition_id'], ['user_editions.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ),
    sa.ForeignKeyConstraint(['new_event_version_id'], ['event_versions.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('notification_deliveries',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('edition_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('channel', sa.String(length=16), server_default='none', nullable=False),
    sa.Column('device_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.String(length=32), server_default='pending', nullable=False),
    sa.Column('ttl_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('retry_count', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provider_receipt_id', sa.String(length=255), nullable=True),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('device_received_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('opened_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.CheckConstraint("channel IN ('web_push', 'email', 'none')", name='ck_notification_deliveries_channel'),
    sa.CheckConstraint("status IN ('pending', 'accepted', 'unknown_pending_reconcile', 'delivered', 'opened', 'failed', 'expired', 'suppressed_dnd', 'suppressed_silent')", name='ck_notification_deliveries_status'),
    sa.ForeignKeyConstraint(['device_id'], ['user_devices.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['edition_id'], ['user_editions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('edition_id', name='uq_notification_deliveries_edition_id')
    )
    op.create_table('job_queue',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('job_type', sa.String(length=64), nullable=False),
    sa.Column('dedup_key', sa.String(length=128), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('run_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('lease_owner', sa.String(length=160), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('max_attempts', sa.Integer(), server_default=sa.text('3'), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.CheckConstraint("status IN ('pending', 'leased', 'done', 'failed', 'cancelled')", name='ck_job_queue_status'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dedup_key')
    )
    op.create_table('ops_cost_ledger',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('billing_month', sa.CHAR(length=7), nullable=False),
    sa.Column('cost_category', sa.String(length=32), nullable=False),
    sa.Column('ref_id', sa.String(length=160), nullable=True),
    sa.Column('model_name', sa.String(length=64), nullable=True),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('quantity', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('estimated_cost_cny', sa.Numeric(precision=10, scale=4), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("cost_category IN ('infra_fixed', 'llm_summary', 'llm_translate', 'llm_retry', 'llm_long_article', 'email_otp', 'email_security', 'email_fallback', 'push_test', 'push_retry', 'fetch_body_req')", name='ck_ops_cost_ledger_cost_category'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('source_health_logs',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('source_id', sa.BigInteger(), nullable=False),
    sa.Column('event_type', sa.String(length=32), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('http_status', sa.SmallInteger(), nullable=True),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("event_type IN ('fetch_list_ok', 'fetch_body_ok', 'fetch_fail', 'quota_hit', 'policy_changed', 'article_load_fail')", name='ck_source_health_logs_event_type'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('deletion_tombstones',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('entity_type', sa.String(length=16), server_default='user', nullable=False),
    sa.Column('target_user_id', sa.BigInteger(), nullable=False),
    sa.Column('email_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("entity_type IN ('user')", name='ck_deletion_tombstones_entity_type'),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('deletion_tombstones')
    op.drop_table('source_health_logs')
    op.drop_table('ops_cost_ledger')
    op.drop_table('job_queue')
    op.drop_table('notification_deliveries')
    op.drop_table('user_correction_notices')
    op.drop_table('user_event_deliveries')
    op.drop_table('edition_items')
    op.drop_table('user_editions')
