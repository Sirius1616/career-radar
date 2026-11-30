"""sponsorship classifications

Revision ID: 6c1a9f04d2b7
Revises: 42f2c346df19
Create Date: 2026-11-30 10:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '6c1a9f04d2b7'
down_revision: str | None = '42f2c346df19'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('sponsorship_classifications',
    sa.Column('job_id', sa.Uuid(), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('classification', sa.String(length=30), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('evidence', sa.Text(), server_default='[]', nullable=False),
    sa.Column('source_urls', sa.Text(), server_default='[]', nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ai_model', sa.String(length=60), nullable=True),
    sa.Column('escalations', sa.Integer(), server_default='0', nullable=False),
    sa.Column('classification_failed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_sponsorship_classifications_created_by_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_sponsorship_classifications_job_id_jobs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_sponsorship_classifications')),
    sa.UniqueConstraint('job_id', name=op.f('uq_sponsorship_classifications_job_id'))
    )
    op.create_index(op.f('ix_sponsorship_classifications_content_hash'), 'sponsorship_classifications', ['content_hash'], unique=False)
    op.create_index(op.f('ix_sponsorship_classifications_created_by'), 'sponsorship_classifications', ['created_by'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_sponsorship_classifications_created_by'), table_name='sponsorship_classifications')
    op.drop_index(op.f('ix_sponsorship_classifications_content_hash'), table_name='sponsorship_classifications')
    op.drop_table('sponsorship_classifications')
