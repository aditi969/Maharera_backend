"""Add website_health_checks and system_notifications tables.

Revision ID: 004_add_website_health_and_alerts
Revises: 003_add_cert_extraction_columns
Create Date: 2026-12-05 18:25:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "004_add_website_health_and_alerts"
down_revision: Union[str, None] = "003_add_cert_extraction_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "website_health_checks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("http_status_code", sa.Integer(), nullable=True),
        sa.Column("response_time_ms", sa.Float(), nullable=True),
        sa.Column("target_url", sa.String(length=500), nullable=False),
        sa.Column("issue_type", sa.String(length=100), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_website_health_checks_status", "website_health_checks", ["status"])
    op.create_index("ix_website_health_checks_checked_at", "website_health_checks", ["checked_at"])

    op.create_table(
        "system_notifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_key", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("website_status", sa.String(length=30), nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("incident_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_system_notifications_event_key", "system_notifications", ["event_key"])
    op.create_index("ix_system_notifications_created_at", "system_notifications", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_system_notifications_created_at", table_name="system_notifications")
    op.drop_index("ix_system_notifications_event_key", table_name="system_notifications")
    op.drop_table("system_notifications")
    op.drop_index("ix_website_health_checks_checked_at", table_name="website_health_checks")
    op.drop_index("ix_website_health_checks_status", table_name="website_health_checks")
    op.drop_table("website_health_checks")
