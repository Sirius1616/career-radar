"""workflow execution history

Revision ID: b8f0c1d2e3a4
Revises: 1f7a25c6ab97
Create Date: 2026-11-30 10:39:48.530847

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = 'b8f0c1d2e3a4'
down_revision: str | None = '1f7a25c6ab97'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('workflow_executions',
    sa.Column('workflow_name', sa.String(length=60), nullable=False),
    sa.Column('instance_id', sa.String(length=255), nullable=False),
    sa.Column('trigger', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('idempotency_key', sa.String(length=255), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='1', nullable=False),
    sa.Column('result', sa.Text(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_executions'))
    )
    op.create_index(op.f('ix_workflow_executions_idempotency_key'), 'workflow_executions', ['idempotency_key'], unique=True)
    op.create_index(op.f('ix_workflow_executions_instance_id'), 'workflow_executions', ['instance_id'], unique=False)
    op.create_index(op.f('ix_workflow_executions_status'), 'workflow_executions', ['status'], unique=False)
    op.create_index(op.f('ix_workflow_executions_workflow_name'), 'workflow_executions', ['workflow_name'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_workflow_executions_workflow_name'), table_name='workflow_executions')
    op.drop_index(op.f('ix_workflow_executions_status'), table_name='workflow_executions')
    op.drop_index(op.f('ix_workflow_executions_instance_id'), table_name='workflow_executions')
    op.drop_index(op.f('ix_workflow_executions_idempotency_key'), table_name='workflow_executions')
    op.drop_table('workflow_executions')
