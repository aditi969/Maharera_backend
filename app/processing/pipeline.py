"""Ingestion pipeline: EXTRACT -> CLEAN -> NORMALIZE -> VALIDATE -> DEDUPLICATE -> STORE.

Preserves exact source data and extraction metadata while recording validation flags and data quality checks.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.timezone_utils import now_ist
from app.models.models import Project, ProjectRaw, ScrapeJob, ScrapeLog
from app.processing.validator import validate_project_record
from app.services.export_service import (
    CHUNKED_SLOT_GROUPS,
    EXCEL_CHUNK_LIMIT,
    OPTIONAL_JSON_FIELDS,
    RAW_56_COLUMNS,
    STRICT_JSON_FIELDS,
    assert_no_analytics_summary_in_payload,
    normalize_json_text,
    pack_into_fixed_slots,
    serialize_raw_scalar,
)


_RAW_FIELD_ALIASES: Dict[str, Tuple[str, ...]] = {
    "registration_number": ("registration_number", "Registration Number", "rera_id", "Rera ID"),
    "date_of_registration": ("date_of_registration", "Date of Registration"),
    "rera_id": ("rera_id", "Rera ID", "registration_number", "Registration Number"),
    "project_location": ("project_location", "Project Location", "project_state"),
    "project_type": ("project_type", "Project Type"),
    "project_name": ("project_name", "Project Name"),
    "survey_no": ("survey_no", "Survey No"),
    "permissible_builtup_area": ("permissible_builtup_area", "Permissible Builtup Area"),
    "sanctioned_builtup_area": ("sanctioned_builtup_area", "Sanctioned Builtup Area"),
    "total_land_area": ("total_land_area", "Total Land Area"),
    "aggregate_area": ("aggregate_area", "Aggregate area"),
    "land_area_applied": ("land_area_applied", "Land Area for Project Applied for this Registration"),
    "project_completion_date_original": ("project_completion_date_original", "Project proposed completion date original"),
    "project_completion_date_revised": ("project_completion_date_revised", "Project proposed completion date revised"),
    "longitude": ("longitude", "Longitude"),
    "latitude": ("latitude", "Latitude"),
    "has_investors": ("has_investors", "Are there any Investor other than the Promoter in the Project"),
    "state_ut": ("state_ut", "State_UT"),
    "district": ("district", "District", "project_district"),
    "project_district": ("project_district", "Project District", "district", "District"),
    "taluka": ("taluka", "Taluka"),
    "village": ("village", "Village"),
    "address": ("address", "Address"),
    "street_name": ("street_name", "Street Name"),
    "pin_code": ("pin_code", "Pin_Code"),
    "boundaries_east": ("boundaries_east", "Boundaries_East"),
    "boundaries_west": ("boundaries_west", "Boundaries_West"),
    "boundaries_south": ("boundaries_south", "Boundaries_South"),
    "boundaries_north": ("boundaries_north", "Boundaries_North"),
    "promoter_details": ("promoter_details", "Promoter_Details"),
    "bhk_details": ("bhk_details", "BHK_Details"),
    "building_details": ("building_details", "Building_Details"),
    "summary_of_apartments": ("summary_of_apartments", "Summary_of_Apartments/Units"),
    "past_experience_info": ("past_experience_info",),
    "litigations": ("litigations", "Litigations related to the project ?"),
    "all_parking_details": ("all_parking_details", "All_Parking_Details"),
    "bank_name": ("bank_name", "Bank Name"),
    "ifsc_code": ("ifsc_code", "IFSC Code"),
    "bank_address": ("bank_address", "Bank Address"),
    "project_status": ("project_status", "ProjectStatus", "Project Status"),
    "locality": ("locality", "Locality"),
    "organization": ("organization", "Organization"),
    "last_modified": ("last_modified", "Last_Modified"),
    "commencing_from": ("commencing_from", "Commencing From"),
    "leftmost_date": ("leftmost_date", "Leftmost Date"),
    "ending_with": ("ending_with", "Ending With"),
    "cert_date_source": ("cert_date_source", "Cert_Date_Source"),
}


def _first_non_empty_raw(raw_record: Dict[str, Any], aliases: Tuple[str, ...]) -> Any:
    for key in aliases:
        if key not in raw_record:
            continue
        val = raw_record[key]
        if val is None:
            continue
        if isinstance(val, (dict, list)):
            return val
        text = str(val).strip()
        if text and text not in ("None", "nan", "NaN", "null"):
            return val
    return None


def build_raw_project_payload(raw_record: Dict[str, Any], fallback_rera_id: str) -> Dict[str, Optional[str]]:
    """Build an exact 56-column raw payload preserving original scraped values and JSON."""
    payload: Dict[str, Optional[str]] = {col: None for col in RAW_56_COLUMNS}

    for col in RAW_56_COLUMNS:
        if col in CHUNKED_SLOT_GROUPS:
            continue
        if any(col in slots[1:] for slots in CHUNKED_SLOT_GROUPS.values()):
            continue

        aliases = _RAW_FIELD_ALIASES.get(col, (col,))
        raw_val = _first_non_empty_raw(raw_record, aliases)
        if raw_val is None:
            continue

        if col in STRICT_JSON_FIELDS:
            serialized = normalize_json_text(raw_val, force_json_only=True)
        elif col in OPTIONAL_JSON_FIELDS:
            serialized = normalize_json_text(raw_val, force_json_only=False)
        else:
            serialized = serialize_raw_scalar(raw_val)

        payload[col] = serialized if serialized != "" else None

    # Ensure identifiers are populated consistently
    resolved_rera_id = (payload.get("rera_id") or payload.get("registration_number") or fallback_rera_id).strip()
    payload["rera_id"] = resolved_rera_id
    if not payload.get("registration_number"):
        payload["registration_number"] = resolved_rera_id

    # Assemble and pack multi-part columns strictly within the 56-column slots
    for base_col, slot_names in CHUNKED_SLOT_GROUPS.items():
        base_raw = _first_non_empty_raw(raw_record, _RAW_FIELD_ALIASES.get(base_col, (base_col,)))
        if isinstance(base_raw, (dict, list)):
            combined = normalize_json_text(base_raw, force_json_only=True)
        else:
            parts: List[str] = []
            if base_raw is not None:
                parts.append(serialize_raw_scalar(base_raw))
            for part_col in slot_names[1:]:
                p_val = raw_record.get(part_col)
                if p_val is not None:
                    p_str = serialize_raw_scalar(p_val)
                    if p_str:
                        parts.append(p_str)
            combined = "".join(parts)
            if combined and base_col in STRICT_JSON_FIELDS:
                combined = normalize_json_text(combined, force_json_only=True)

        if combined:
            packed = pack_into_fixed_slots(combined, slot_names, limit=EXCEL_CHUNK_LIMIT)
            for slot_name, slot_val in packed.items():
                payload[slot_name] = slot_val if slot_val != "" else None

    return payload


class IngestionPipeline:
    def __init__(self, db: Session):
        self.db = db

    def upsert_project_raw(
        self,
        raw_record: Dict[str, Any],
        fallback_rera_id: str,
    ) -> Tuple[ProjectRaw, bool]:
        """Insert or update the exact 56-column raw record in projects_raw."""
        raw_payload = build_raw_project_payload(raw_record, fallback_rera_id=fallback_rera_id)
        assert_no_analytics_summary_in_payload(raw_payload)
        rera_id = raw_payload["rera_id"] or fallback_rera_id

        existing = self.db.query(ProjectRaw).filter(ProjectRaw.rera_id == rera_id).first()
        if existing is None and raw_payload.get("registration_number"):
            existing = (
                self.db.query(ProjectRaw)
                .filter(ProjectRaw.registration_number == raw_payload["registration_number"])
                .first()
            )

        is_new = existing is None
        if existing is not None:
            chunked_slot_set = {slot for slots in CHUNKED_SLOT_GROUPS.values() for slot in slots}
            # Update chunked groups atomically so stale _partN chunks never survive
            for base_col, slot_names in CHUNKED_SLOT_GROUPS.items():
                if raw_payload.get(base_col):
                    for slot_name in slot_names:
                        setattr(existing, slot_name, raw_payload.get(slot_name))

            for col in RAW_56_COLUMNS:
                if col in chunked_slot_set or col == "rera_id":
                    continue
                val = raw_payload.get(col)
                old_val = getattr(existing, col)
                if (val is None or val == "") and (old_val is not None and old_val != ""):
                    continue
                setattr(existing, col, val)
            return existing, False

        raw_obj = ProjectRaw(**raw_payload)
        self.db.add(raw_obj)
        return raw_obj, is_new

    def ingest_project(
        self,
        raw_record: Dict[str, Any],
        job_id: Optional[str] = None
    ) -> Tuple[Project, bool, List[str]]:
        """Ingest a single project record into both projects (analytics) and projects_raw (56-col raw).
        
        Returns:
            (project_instance, is_new_record, validation_errors)
        """
        cleaned, errors, validation_status = validate_project_record(raw_record)
        rera_id = cleaned["rera_id"]

        allowed_cols = {c.name for c in Project.__table__.columns}
        valid_cleaned = {k: v for k, v in cleaned.items() if k in allowed_cols}

        # Deduplication check
        existing = self.db.query(Project).filter(Project.rera_id == rera_id).first()
        is_new = existing is None

        if existing:
            # Update fields while preserving previously available data if new field is missing/empty
            for key, val in valid_cleaned.items():
                if hasattr(existing, key):
                    old_val = getattr(existing, key)
                    # If incoming value is empty/null and old value was present, preserve old value
                    if (val is None or val == "" or val == {} or val == []) and (old_val is not None and old_val != "" and old_val != {} and old_val != []):
                        continue
                    setattr(existing, key, val)
            existing.scraped_at = now_ist()
            project = existing
        else:
            project = Project(**valid_cleaned)
            self.db.add(project)

        self.upsert_project_raw(raw_record, fallback_rera_id=rera_id)
        self.db.flush()
        return project, is_new, errors

    def ingest_batch(
        self,
        records: List[Dict[str, Any]],
        job_id: Optional[str] = None
    ) -> Dict[str, int]:
        """Ingest a list of raw records with transaction management."""
        stats = {
            "total": len(records),
            "inserted": 0,
            "updated": 0,
            "errors": 0,
        }

        try:
            for rec in records:
                try:
                    _, is_new, errs = self.ingest_project(rec, job_id=job_id)
                    if is_new:
                        stats["inserted"] += 1
                    else:
                        stats["updated"] += 1
                    if errs:
                        stats["errors"] += len(errs)
                except Exception as row_err:
                    self.db.rollback()
                    stats["errors"] += 1
                    continue
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        return stats

