"""Accounts, security, preferences, bookmarks and reading state

Revision ID: 0003_members
Revises: 0002_content
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0003_members'
down_revision: Union[str, None] = '0002_content'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('users',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('email', postgresql.CITEXT(), nullable=False),
    sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('role', sa.String(length=16), server_default='member', nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('totp_secret_enc', sa.LargeBinary(), nullable=True),
    sa.Column('totp_enabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('recovery_codes_hash', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('onboarding_completed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role IN ('member', 'admin')", name='ck_users_role'),
    sa.CheckConstraint("status IN ('active', 'suspended')", name='ck_users_status'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('invites',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('code_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('code_prefix', sa.String(length=8), nullable=False),
    sa.Column('note', sa.String(length=80), nullable=True),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('redeemed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('redeemed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('active', 'redeemed', 'revoked', 'expired')", name='ck_invites_status'),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['redeemed_by_user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code_hash')
    )
    op.create_table('verification_tokens',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('purpose', sa.String(length=24), nullable=False),
    sa.Column('target_email', postgresql.CITEXT(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('token_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('failed_attempts', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('invalidated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("purpose IN ('register_otp', 'register_ticket', 'password_reset', 'email_change')", name='ck_verification_tokens_purpose'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('user_devices',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('device_name', sa.String(length=120), nullable=False),
    sa.Column('device_type', sa.String(length=20), nullable=False),
    sa.Column('user_agent_summary', sa.String(length=240), nullable=True),
    sa.Column('is_primary_push', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('allow_offline_cache', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('push_endpoint', sa.Text(), nullable=True),
    sa.Column('push_p256dh', sa.Text(), nullable=True),
    sa.Column('push_auth', sa.Text(), nullable=True),
    sa.Column('push_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('last_active_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("device_type IN ('ios_pwa', 'android_pwa', 'desktop_web', 'mobile_web')", name='ck_user_devices_device_type'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('sessions',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('device_id', sa.BigInteger(), nullable=False),
    sa.Column('session_token_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('csrf_token_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('keep_logged_in', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ip_prefix', sa.String(length=64), nullable=True),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['device_id'], ['user_devices.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('session_token_hash')
    )
    op.create_table('user_preferences',
    sa.Column('user_id', sa.BigInteger(), autoincrement=False, nullable=False),
    sa.Column('timezone', sa.String(length=64), server_default='Asia/Shanghai', nullable=False),
    sa.Column('slot_morning_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('slot_noon_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('slot_evening_enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('slot_morning', sa.Time(), server_default=sa.text("'07:30'"), nullable=False),
    sa.Column('slot_noon', sa.Time(), server_default=sa.text("'12:30'"), nullable=False),
    sa.Column('slot_evening', sa.Time(), server_default=sa.text("'19:30'"), nullable=False),
    sa.Column('dnd_start', sa.Time(), server_default=sa.text("'22:00'"), nullable=False),
    sa.Column('dnd_end', sa.Time(), server_default=sa.text("'07:00'"), nullable=False),
    sa.Column('silent_on_empty', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('only_followed_mode', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('show_preview_in_push', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('fallback_email_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('primary_channel', sa.String(length=16), server_default='web_push', nullable=False),
    sa.Column('font_size_step', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
    sa.Column('ui_lang', sa.String(length=16), server_default='zh-CN', nullable=False),
    sa.Column('version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("primary_channel IN ('web_push', 'email', 'inbox_only')", name='ck_user_preferences_primary_channel'),
    sa.CheckConstraint("ui_lang IN ('zh-CN', 'zh-TW', 'en')", name='ck_user_preferences_ui_lang'),
    sa.CheckConstraint('font_size_step BETWEEN 0 AND 2', name='ck_user_preferences_font_size_step'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id')
    )
    op.create_table('user_follows',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('target_type', sa.String(length=16), nullable=False),
    sa.Column('target_key', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("target_type IN ('region', 'category', 'person', 'topic')", name='ck_user_follows_target_type'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'target_type', 'target_key', name='uq_user_follows_user_target')
    )
    op.create_table('user_blocks',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('target_type', sa.String(length=16), nullable=False),
    sa.Column('target_key', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("target_type IN ('category', 'entity', 'keyword')", name='ck_user_blocks_target_type'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'target_type', 'target_key', name='uq_user_blocks_user_target')
    )
    op.create_table('bookmark_folders',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'name', name='uq_bookmark_folders_user_name')
    )
    op.create_table('bookmarks',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('saved_event_version_id', sa.BigInteger(), nullable=False),
    sa.Column('folder_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ),
    sa.ForeignKeyConstraint(['folder_id'], ['bookmark_folders.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['saved_event_version_id'], ['event_versions.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'event_id', name='uq_bookmarks_user_event')
    )
    op.create_table('read_progress',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=False),
    sa.Column('article_version_no', sa.Integer(), nullable=False),
    sa.Column('last_paragraph_index', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('scroll_ratio', sa.Numeric(precision=4, scale=3), server_default=sa.text('0'), nullable=False),
    sa.Column('is_read_confirmed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('scroll_ratio >= 0 AND scroll_ratio <= 1', name='ck_read_progress_scroll_ratio'),
    sa.ForeignKeyConstraint(['article_id'], ['articles.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'article_id', 'article_version_no', name='uq_read_progress_user_article_version')
    )
    op.create_table('user_event_reads',
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('event_version_id', sa.BigInteger(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('read_article_id', sa.BigInteger(), nullable=False),
    sa.Column('read_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ),
    sa.ForeignKeyConstraint(['event_version_id'], ['event_versions.id'], ),
    sa.ForeignKeyConstraint(['read_article_id'], ['articles.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'event_version_id')
    )
    op.create_table('read_logs',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('region', sa.String(length=16), nullable=False),
    sa.Column('primary_category_id', sa.SmallInteger(), nullable=False),
    sa.Column('read_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('read_logs')
    op.drop_table('user_event_reads')
    op.drop_table('read_progress')
    op.drop_table('bookmarks')
    op.drop_table('bookmark_folders')
    op.drop_table('user_blocks')
    op.drop_table('user_follows')
    op.drop_table('user_preferences')
    op.drop_table('sessions')
    op.drop_table('user_devices')
    op.drop_table('verification_tokens')
    op.drop_table('invites')
    op.drop_table('users')
