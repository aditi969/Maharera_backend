"""Add address and street_name columns to projects table.

Revision ID: 002_add_address_street_name
Revises: 001_initial_schema
Create Date: 2026-12-03 19:08:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '002_add_address_street_name'
down_revision: Union[str, None] = '001_initial_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('projects', sa.Column('address', sa.Text(), nullable=True))
    op.add_column('projects', sa.Column('street_name', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('projects', 'street_name')
    op.drop_column('projects', 'address')
