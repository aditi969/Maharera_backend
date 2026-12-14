"""RERA INSIGHT - PostgreSQL & PL/pgSQL Script Exporter.

Exports scraped MahaRERA records to production-ready PostgreSQL / PL/pgSQL (.sql) script
with table DDL, PL/pgSQL validation triggers, and ON CONFLICT DO UPDATE upsert statements.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Union

import pandas as pd


def _escape_sql_val(val: Any) -> str:
    """Format a Python value as a valid PostgreSQL literal."""
    if val is None or pd.isna(val) or val == "" or str(val).strip().lower() in ("none", "null", "nan"):
        return "NULL"

    if isinstance(val, (int, float)):
        return str(val)

    if isinstance(val, (date, datetime)):
        return f"'{val.strftime('%Y-%m-%d')}'"

    if isinstance(val, (dict, list)):
        dumped = json.dumps(val, ensure_ascii=False)
        return f"$${dumped}$$::jsonb"

    val_str = str(val).strip()

    # Check if string looks like JSON
    if (val_str.startswith("{") and val_str.endswith("}")) or (val_str.startswith("[") and val_str.endswith("]")):
        return f"$${val_str}$$::jsonb"

    # Use dollar-quoting for strings containing quotes or multiline text
    if "'" in val_str or "\n" in val_str or "\r" in val_str or "\\" in val_str:
        return f"$${val_str}$$"

    return f"'{val_str}'"


def generate_postgresql_dump(
    records: List[Dict[str, Any]],
    output_sql_path: Union[str, Path],
    job_id: str = "export",
) -> Path:
    """Generate a standalone .sql file executable in PostgreSQL / pgAdmin / DBeaver / psql."""
    out_path = Path(output_sql_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Standard column mapping from MahaRERA scraped fields to PostgreSQL table
    sql_lines = [
        "-- ====================================================================",
        "-- RERA INSIGHT: PostgreSQL & PL/pgSQL Project Ingestion Script",
        f"-- Generated At: {datetime.now().isoformat()}",
        f"-- Scrape Job:   {job_id}",
        f"-- Total Rows:   {len(records)}",
        "-- ====================================================================",
        "",
        "BEGIN;",
        "",
        "-- Ensure schema and tables exist",
        "CREATE TABLE IF NOT EXISTS projects (",
        "    rera_id VARCHAR(32) PRIMARY KEY,",
        "    registration_number VARCHAR(64),",
        "    date_of_registration DATE,",
        "    project_name VARCHAR(255),",
        "    project_location TEXT,",
        "    project_type VARCHAR(64),",
        "    project_status VARCHAR(64),",
        "    district VARCHAR(64),",
        "    taluka VARCHAR(64),",
        "    village VARCHAR(128),",
        "    address TEXT,",
        "    street_name VARCHAR(255),",
        "    state_ut VARCHAR(64) DEFAULT 'MAHARASHTRA',",
        "    locality VARCHAR(255),",
        "    pin_code VARCHAR(16),",
        "    longitude NUMERIC(10, 6),",
        "    latitude NUMERIC(10, 6),",
        "    survey_no VARCHAR(255),",
        "    total_land_area VARCHAR(64),",
        "    aggregate_area VARCHAR(64),",
        "    land_area_applied VARCHAR(64),",
        "    permissible_builtup_area VARCHAR(64),",
        "    sanctioned_builtup_area VARCHAR(64),",
        "    project_completion_date_original DATE,",
        "    project_completion_date_revised DATE,",
        "    boundaries_east TEXT,",
        "    boundaries_west TEXT,",
        "    boundaries_south TEXT,",
        "    boundaries_north TEXT,",
        "    promoter_details TEXT,",
        "    has_investors VARCHAR(16),",
        "    past_experience_info TEXT,",
        "    litigations TEXT,",
        "    bank_name VARCHAR(128),",
        "    ifsc_code VARCHAR(32),",
        "    bank_address TEXT,",
        "    bhk_details JSONB,",
        "    building_details JSONB,",
        "    summary_of_apartments JSONB,",
        "    all_parking_details JSONB,",
        "    organization VARCHAR(128),",
        "    last_modified VARCHAR(64),",
        "    commencing_from DATE,",
        "    leftmost_date DATE,",
        "    ending_with DATE,",
        "    cert_date_source VARCHAR(64),",
        "    source_url TEXT,",
        "    scrape_job_id VARCHAR(64),",
        "    validation_status VARCHAR(32) DEFAULT 'VALID',",
        "    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,",
        "    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP",
        ");",
        "",
        "-- PL/pgSQL Validation Trigger",
        "CREATE OR REPLACE FUNCTION validate_project_record()",
        "RETURNS TRIGGER AS $$",
        "BEGIN",
        "    IF NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL THEN",
        "        IF NEW.latitude < 15.60 OR NEW.latitude > 22.05 OR NEW.longitude < 72.60 OR NEW.longitude > 80.90 THEN",
        "            NEW.validation_status := 'INVALID_COORDINATES';",
        "        ELSE",
        "            NEW.validation_status := 'VALID';",
        "        END IF;",
        "    END IF;",
        "    NEW.updated_at = CURRENT_TIMESTAMP;",
        "    RETURN NEW;",
        "END;",
        "$$ LANGUAGE plpgsql;",
        "",
        "DROP TRIGGER IF EXISTS trg_validate_project ON projects;",
        "CREATE TRIGGER trg_validate_project",
        "BEFORE INSERT OR UPDATE ON projects",
        "FOR EACH ROW",
        "EXECUTE FUNCTION validate_project_record();",
        "",
        "-- Insert / Upsert Scraped Project Records",
    ]

    for rec in records:
        # Resolve RERA ID
        rera_id = rec.get("rera_id") or rec.get("registration_number") or rec.get("Rera ID") or rec.get("Registration Number")
        if not rera_id or pd.isna(rera_id):
            continue

        rera_id_clean = str(rera_id).strip()

        col_map = {
            "rera_id": rera_id_clean,
            "registration_number": rec.get("registration_number") or rec.get("Registration Number") or rera_id_clean,
            "date_of_registration": rec.get("date_of_registration") or rec.get("Date of Registration"),
            "project_name": rec.get("project_name") or rec.get("Project Name"),
            "project_location": rec.get("project_location") or rec.get("Project Location") or rec.get("project_state"),
            "project_type": rec.get("project_type") or rec.get("Project Type"),
            "project_status": rec.get("project_status") or rec.get("ProjectStatus"),
            "district": rec.get("district") or rec.get("District"),
            "taluka": rec.get("taluka") or rec.get("Taluka"),
            "village": rec.get("village") or rec.get("Village"),
            "address": rec.get("address") or rec.get("Address"),
            "street_name": rec.get("street_name") or rec.get("Street Name"),
            "state_ut": rec.get("state_ut") or rec.get("State_UT") or "MAHARASHTRA",
            "locality": rec.get("locality") or rec.get("Locality"),
            "pin_code": rec.get("pin_code") or rec.get("Pin_Code"),
            "longitude": rec.get("longitude") or rec.get("Longitude"),
            "latitude": rec.get("latitude") or rec.get("Latitude"),
            "survey_no": rec.get("survey_no"),
            "total_land_area": rec.get("total_land_area") or rec.get("Total Land Area"),
            "aggregate_area": rec.get("aggregate_area") or rec.get("Aggregate area"),
            "land_area_applied": rec.get("land_area_applied") or rec.get("Land Area for Project Applied for this Registration"),
            "permissible_builtup_area": rec.get("permissible_builtup_area") or rec.get("Permissible Builtup Area"),
            "sanctioned_builtup_area": rec.get("sanctioned_builtup_area") or rec.get("Sanctioned Builtup Area"),
            "project_completion_date_original": rec.get("project_completion_date_original") or rec.get("Project proposed completion date original"),
            "project_completion_date_revised": rec.get("project_completion_date_revised") or rec.get("Project proposed completion date revised"),
            "boundaries_east": rec.get("boundaries_east") or rec.get("Boundaries_East"),
            "boundaries_west": rec.get("boundaries_west") or rec.get("Boundaries_West"),
            "boundaries_south": rec.get("boundaries_south") or rec.get("Boundaries_South"),
            "boundaries_north": rec.get("boundaries_north") or rec.get("Boundaries_North"),
            "promoter_details": rec.get("promoter_details") or rec.get("Promoter_Details"),
            "has_investors": rec.get("has_investors") or rec.get("Are there any Investor other than the Promoter in the Project"),
            "past_experience_info": rec.get("past_experience_info"),
            "litigations": rec.get("litigations") or rec.get("Litigations related to the project ?"),
            "bank_name": rec.get("bank_name") or rec.get("Bank Name"),
            "ifsc_code": rec.get("ifsc_code") or rec.get("IFSC Code"),
            "bank_address": rec.get("bank_address") or rec.get("Bank Address"),
            "organization": rec.get("organization") or rec.get("Organization"),
            "last_modified": rec.get("last_modified") or rec.get("Last_Modified"),
            "commencing_from": rec.get("commencing_from") or rec.get("Commencing From"),
            "leftmost_date": rec.get("leftmost_date") or rec.get("Leftmost Date"),
            "ending_with": rec.get("ending_with") or rec.get("Ending With"),
            "cert_date_source": rec.get("cert_date_source") or rec.get("Cert_Date_Source"),
            "source_url": rec.get("source_url"),
            "scrape_job_id": job_id,
        }

        # JSON fields
        for json_key, possible_keys in [
            ("bhk_details", ["bhk_details", "bhk_details_part2"]),
            ("building_details", ["building_details"]),
            ("summary_of_apartments", ["summary_of_apartments", "Summary_of_Apartments/Units"]),
            ("all_parking_details", ["all_parking_details", "All_Parking_Details"]),
        ]:
            for pk in possible_keys:
                if rec.get(pk) and not pd.isna(rec.get(pk)):
                    col_map[json_key] = rec.get(pk)
                    break

        cols = list(col_map.keys())
        escaped_vals = [_escape_sql_val(col_map[c]) for c in cols]

        update_assignments = [f"    {c} = EXCLUDED.{c}" for c in cols if c != "rera_id"]

        stmt = (
            f"INSERT INTO projects ({', '.join(cols)})\n"
            f"VALUES ({', '.join(escaped_vals)})\n"
            f"ON CONFLICT (rera_id) DO UPDATE SET\n"
            f"{',\n'.join(update_assignments)},\n"
            f"    updated_at = CURRENT_TIMESTAMP;\n"
        )
        sql_lines.append(stmt)

    sql_lines.append("COMMIT;")
    sql_lines.append("")

    content = "\n".join(sql_lines)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)

    return out_path

