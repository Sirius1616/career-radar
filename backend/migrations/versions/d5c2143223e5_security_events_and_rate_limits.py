"""security events and rate limits

Revision ID: d5c2143223e5
Revises: b8f0c1d2e3a4
Create Date: 2026-11-30 11:09:38.670073

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = 'd5c2143223e5'
down_revision: str | None = 'b8f0c1d2e3a4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('rate_limit_counters',
    sa.Column('bucket', sa.String(length=60), nullable=False),
    sa.Column('identity', sa.String(length=255), nullable=False),
    sa.Column('window_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_limit_counters')),
    sa.UniqueConstraint('bucket', 'identity', 'window_start', name='uq_rate_limit_counters_window')
    )
    op.create_index(op.f('ix_rate_limit_counters_bucket'), 'rate_limit_counters', ['bucket'], unique=False)
    op.create_index(op.f('ix_rate_limit_counters_identity'), 'rate_limit_counters', ['identity'], unique=False)
    op.create_table('security_events',
    sa.Column('event_type', sa.String(length=60), nullable=False),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('subject', sa.String(length=255), nullable=True),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('ip_address', sa.String(length=64), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_security_events_actor_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_security_events'))
    )
    op.create_index(op.f('ix_security_events_actor_id'), 'security_events', ['actor_id'], unique=False)
    op.create_index(op.f('ix_security_events_event_type'), 'security_events', ['event_type'], unique=False)

def downgrade() -> None:
    op.drop_index(op.f('ix_security_events_event_type'), table_name='security_events')
    op.drop_index(op.f('ix_security_events_actor_id'), table_name='security_events')
    op.drop_table('security_events')
    op.drop_index(op.f('ix_rate_limit_counters_identity'), table_name='rate_limit_counters')
    op.drop_index(op.f('ix_rate_limit_counters_bucket'), table_name='rate_limit_counters')
    op.drop_table('rate_limit_counters')
