"""uploaded cv documents

Revision ID: b8f4c1e2a7d9
Revises: d5c2143223e5
Create Date: 2026-11-30 12:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = 'b8f4c1e2a7d9'
down_revision: str | None = 'd5c2143223e5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'uploaded_cv_documents',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('original_filename', sa.String(length=255), nullable=False),
        sa.Column('content_type', sa.String(length=120), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('storage_key', sa.String(length=80), nullable=False),
        sa.Column('extracted_text', sa.Text(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['user_id'],
            ['users.id'],
            name=op.f('fk_uploaded_cv_documents_user_id_users'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_uploaded_cv_documents')),
        sa.UniqueConstraint(
            'user_id', 'version', name='uq_uploaded_cv_documents_user_version'
        ),
        sa.UniqueConstraint('user_id', 'sha256', name='uq_uploaded_cv_documents_user_hash'),
        sa.UniqueConstraint('storage_key', name=op.f('uq_uploaded_cv_documents_storage_key')),
    )
    op.create_index(
        op.f('ix_uploaded_cv_documents_sha256'), 'uploaded_cv_documents', ['sha256'], unique=False
    )
    op.create_index(
        op.f('ix_uploaded_cv_documents_user_id'), 'uploaded_cv_documents', ['user_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_uploaded_cv_documents_user_id'), table_name='uploaded_cv_documents')
    op.drop_index(op.f('ix_uploaded_cv_documents_sha256'), table_name='uploaded_cv_documents')
    op.drop_table('uploaded_cv_documents')
