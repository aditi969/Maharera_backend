"""Ensure cert_date_source and cert_extraction_status columns exist with sufficient width.

Revision ID: 003_add_cert_extraction_columns
Revises: 002_add_address_street_name
Create Date: 2026-12-05 13:45:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '003_add_cert_extraction_columns'
down_revision: Union[str, None] = '002_add_address_street_name'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS cert_date_source VARCHAR(255)"))
    op.execute(sa.text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS cert_extraction_status VARCHAR(32)"))
    op.execute(sa.text("ALTER TABLE projects ALTER COLUMN cert_date_source TYPE VARCHAR(255)"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_projects_cert_extraction_status ON projects (cert_extraction_status)"))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS ix_projects_cert_extraction_status"))
    op.alter_column('projects', 'cert_date_source', type_=sa.String(length=64))
