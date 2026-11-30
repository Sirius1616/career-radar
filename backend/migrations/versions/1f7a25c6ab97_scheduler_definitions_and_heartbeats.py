"""scheduler definitions and heartbeats

Revision ID: 1f7a25c6ab97
Revises: 5ec915590da5
Create Date: 2026-11-30 10:20:54.014077

"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op


revision: str = '1f7a25c6ab97'
down_revision: str | None = '5ec915590da5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


WORKFLOWS = (
    ('discovery', '0 */3 * * *', 'Discover new postings from active employer feeds'),
    ('historical_discovery', '0 1 * * *', 'Backfill discovery from historical employer feeds'),
    ('availability_recheck', '0 */12 * * *', 'Recheck availability of live job postings'),
    ('sponsorship_verification', '0 2 * * 0', 'Reverify sponsorship stance on tracked jobs'),
    ('application_checks', '0 3 * * *', 'Check status of submitted applications'),
)


def upgrade() -> None:
    op.create_table('scheduler_heartbeats',
    sa.Column('instance_id', sa.String(length=255), nullable=False),
    sa.Column('workflow_name', sa.String(length=60), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_scheduler_heartbeats'))
    )
    op.create_index(op.f('ix_scheduler_heartbeats_instance_id'), 'scheduler_heartbeats', ['instance_id'], unique=False)
    op.create_index(op.f('ix_scheduler_heartbeats_workflow_name'), 'scheduler_heartbeats', ['workflow_name'], unique=False)
    op.create_table('scheduler_leases',
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('holder', sa.String(length=255), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('renewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('name', name=op.f('pk_scheduler_leases'))
    )
    op.create_table('workflow_definitions',
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('cron', sa.String(length=100), nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_definitions')),
    sa.UniqueConstraint('name', name='uq_workflow_definitions_name')
    )
    op.create_index(op.f('ix_workflow_definitions_name'), 'workflow_definitions', ['name'], unique=False)

    now = datetime.now(UTC)
    workflow_table = sa.table(
        'workflow_definitions',
        sa.column('id', sa.Uuid()),
        sa.column('name', sa.String(length=60)),
        sa.column('cron', sa.String(length=100)),
        sa.column('enabled', sa.Boolean()),
        sa.column('description', sa.Text()),
        sa.column('last_run_at', sa.DateTime(timezone=True)),
        sa.column('created_at', sa.DateTime(timezone=True)),
        sa.column('updated_at', sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        workflow_table,
        [
            {
                'id': uuid.uuid4(),
                'name': name,
                'cron': cron,
                'enabled': True,
                'description': description,
                'last_run_at': None,
                'created_at': now,
                'updated_at': now,
            }
            for name, cron, description in WORKFLOWS
        ],
    )
    op.execute(
        sa.text(
            'INSERT INTO scheduler_leases (name) VALUES (:name) '
            'ON CONFLICT (name) DO NOTHING'
        ).bindparams(name='scheduler')
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_workflow_definitions_name'), table_name='workflow_definitions')
    op.drop_table('workflow_definitions')
    op.drop_table('scheduler_leases')
    op.drop_index(op.f('ix_scheduler_heartbeats_workflow_name'), table_name='scheduler_heartbeats')
    op.drop_index(op.f('ix_scheduler_heartbeats_instance_id'), table_name='scheduler_heartbeats')
    op.drop_table('scheduler_heartbeats')
