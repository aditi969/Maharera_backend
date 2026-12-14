"""Ensure projects_raw 56-column table and safe indexes exist.

Revision ID: 005_ensure_projects_raw_table
Revises: 004_add_website_health_and_alerts
Create Date: 2026-12-12 11:45:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = "005_projects_raw"
down_revision: Union[str, None] = "004_add_website_health_and_alerts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS projects_raw (
            registration_number TEXT,
            date_of_registration TEXT,
            rera_id VARCHAR(50) PRIMARY KEY,
            project_location TEXT,
            project_type TEXT,
            project_name TEXT,
            survey_no TEXT,
            permissible_builtup_area TEXT,
            sanctioned_builtup_area TEXT,
            total_land_area TEXT,
            aggregate_area TEXT,
            land_area_applied TEXT,
            project_completion_date_original TEXT,
            project_completion_date_revised TEXT,
            longitude TEXT,
            latitude TEXT,
            has_investors TEXT,
            state_ut TEXT,
            district TEXT,
            project_district TEXT,
            taluka TEXT,
            village TEXT,
            address TEXT,
            street_name TEXT,
            pin_code TEXT,
            boundaries_east TEXT,
            boundaries_west TEXT,
            boundaries_south TEXT,
            boundaries_north TEXT,
            boundaries_north_part2 TEXT,
            promoter_details TEXT,
            promoter_details_part2 TEXT,
            promoter_details_part3 TEXT,
            promoter_details_part4 TEXT,
            promoter_details_part5 TEXT,
            bhk_details TEXT,
            bhk_details_part2 TEXT,
            bhk_details_part3 TEXT,
            bhk_details_part4 TEXT,
            bhk_details_part5 TEXT,
            building_details TEXT,
            summary_of_apartments TEXT,
            past_experience_info TEXT,
            litigations TEXT,
            all_parking_details TEXT,
            bank_name TEXT,
            ifsc_code TEXT,
            bank_address TEXT,
            project_status TEXT,
            locality TEXT,
            organization TEXT,
            last_modified TEXT,
            commencing_from TEXT,
            leftmost_date TEXT,
            ending_with TEXT,
            cert_date_source TEXT
        );
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ix_projects_raw_registration_number
            ON projects_raw (registration_number)
            WHERE registration_number IS NOT NULL AND registration_number <> '';
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_projects_raw_district ON projects_raw (district);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_projects_raw_project_status ON projects_raw (project_status);"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_projects_raw_project_status;")
    op.execute("DROP INDEX IF EXISTS ix_projects_raw_district;")
    op.execute("DROP INDEX IF EXISTS ix_projects_raw_registration_number;")
