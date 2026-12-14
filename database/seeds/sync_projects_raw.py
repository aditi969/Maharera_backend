"""Safely repair and synchronize projects_raw (56 columns) from reference raw data and projects table.

Operations performed inside a transaction (without deleting/truncating existing data):
1. Restore any rows present in the reference TSV file whose projects_raw JSON columns
   previously held analytics-transformed summaries.
2. Clear ONLY analytics-transformed JSON columns (bhk_details*, building_details,
   summary_of_apartments, all_parking_details) on any remaining polluted rows in
   projects_raw while keeping all scalar, promoter, litigation, bank, and date fields intact.
3. Backfill projects present in `projects` but missing from `projects_raw` using all
   clean non-transformed columns (leaving transformed JSON columns NULL so no analytics
   summary JSON pollutes projects_raw).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

csv.field_size_limit(10 * 1024 * 1024)

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.orm import Session

from app.database.session import SessionLocal
from app.models.models import Project, ProjectRaw
from app.processing.pipeline import build_raw_project_payload
from app.services.export_service import (
    CHUNKED_SLOT_GROUPS,
    RAW_56_COLUMNS,
    assert_no_analytics_summary_in_payload,
    normalize_json_text,
    pack_into_fixed_slots,
)

TRANSFORMED_JSON_RESET_COLS: Tuple[str, ...] = (
    "bhk_details",
    "bhk_details_part2",
    "bhk_details_part3",
    "bhk_details_part4",
    "bhk_details_part5",
    "building_details",
    "summary_of_apartments",
    "all_parking_details",
)


def _format_raw_date(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%d-%m-%Y")
    text = str(value).strip()
    return text or None


def _is_row_polluted(row: ProjectRaw) -> bool:
    payload = {col: getattr(row, col, None) for col in RAW_56_COLUMNS}
    try:
        assert_no_analytics_summary_in_payload(payload)
        return False
    except ValueError:
        return True


def load_reference_tsv_rows(tsv_path: Path) -> Dict[str, Dict[str, str]]:
    """Load exact 56-column raw records keyed by uppercase rera_id from reference TSV."""
    if not tsv_path.exists():
        return {}

    records: Dict[str, Dict[str, str]] = {}
    with open(tsv_path, "r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        raw_header = next(reader, [])
        clean_header = [col.strip() for col in raw_header if col.strip()]
        if tuple(clean_header) != RAW_56_COLUMNS:
            raise ValueError(
                f"Reference TSV header mismatch: expected 56 RAW columns, got {len(clean_header)}"
            )
        for row_vals in reader:
            if not row_vals:
                continue
            padded = row_vals[:56] + [""] * max(0, 56 - len(row_vals))
            rec = {col: (padded[idx] if padded[idx] != "" else None) for idx, col in enumerate(RAW_56_COLUMNS)}
            rid = (rec.get("rera_id") or rec.get("registration_number") or "").strip().upper()
            if rid:
                rec["rera_id"] = rid
                if not rec.get("registration_number"):
                    rec["registration_number"] = rid
                records[rid] = rec
    return records


def build_clean_raw_payload_from_project(p: Project) -> Dict[str, Optional[str]]:
    """Build a 56-column ProjectRaw payload from a Project ORM row without analytics-JSON pollution."""
    promoter_norm = normalize_json_text(p.promoter_details, force_json_only=True) if p.promoter_details else ""
    promoter_slots = pack_into_fixed_slots(promoter_norm, CHUNKED_SLOT_GROUPS["promoter_details"])
    north_slots = pack_into_fixed_slots(p.boundaries_north or "", CHUNKED_SLOT_GROUPS["boundaries_north"])

    payload: Dict[str, Optional[str]] = {col: None for col in RAW_56_COLUMNS}
    payload.update(
        {
            "registration_number": (p.registration_number or p.rera_id or "").strip() or None,
            "date_of_registration": _format_raw_date(p.date_of_registration),
            "rera_id": (p.rera_id or "").strip().upper(),
            "project_location": p.project_location,
            "project_type": p.project_type,
            "project_name": p.project_name,
            "survey_no": p.survey_no,
            "permissible_builtup_area": p.permissible_builtup_area,
            "sanctioned_builtup_area": p.sanctioned_builtup_area,
            "total_land_area": p.total_land_area,
            "aggregate_area": p.aggregate_area,
            "land_area_applied": p.land_area_applied,
            "project_completion_date_original": _format_raw_date(p.project_completion_date_original),
            "project_completion_date_revised": _format_raw_date(p.project_completion_date_revised),
            "longitude": str(p.longitude) if p.longitude is not None else None,
            "latitude": str(p.latitude) if p.latitude is not None else None,
            "has_investors": p.has_investors,
            "state_ut": p.state_ut,
            "district": p.district,
            "project_district": p.district,
            "taluka": p.taluka,
            "village": p.village,
            "address": getattr(p, "address", None),
            "street_name": getattr(p, "street_name", None),
            "pin_code": p.pin_code,
            "boundaries_east": p.boundaries_east,
            "boundaries_west": p.boundaries_west,
            "boundaries_south": p.boundaries_south,
            "past_experience_info": p.past_experience_info,
            "litigations": p.litigations,
            "bank_name": p.bank_name,
            "ifsc_code": p.ifsc_code,
            "bank_address": p.bank_address,
            "project_status": p.project_status,
            "locality": p.locality,
            "organization": p.organization,
            "last_modified": p.last_modified,
            "commencing_from": p.commencing_from,
            "leftmost_date": p.leftmost_date,
            "ending_with": p.ending_with,
            "cert_date_source": p.cert_date_source,
        }
    )
    for slot_name, slot_val in {**north_slots, **promoter_slots}.items():
        payload[slot_name] = slot_val or None
    return payload


def sync_projects_raw(
    db: Session,
    *,
    reference_tsv_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Repair polluted projects_raw rows and backfill missing rows from projects."""
    ref_records = load_reference_tsv_rows(reference_tsv_path) if reference_tsv_path else {}

    existing_raw_rows = db.query(ProjectRaw).all()
    raw_by_id: Dict[str, ProjectRaw] = {
        (row.rera_id or "").strip().upper(): row for row in existing_raw_rows if row.rera_id
    }
    seen_reg_nums: Set[str] = {
        (row.registration_number or "").strip().upper()
        for row in existing_raw_rows
        if row.registration_number
    }

    restored_from_ref: List[str] = []
    cleared_analytics_cols: List[str] = []

    for rid, raw_row in raw_by_id.items():
        if not _is_row_polluted(raw_row):
            continue
        if rid in ref_records:
            clean_payload = build_raw_project_payload(ref_records[rid], fallback_rera_id=rid)
            assert_no_analytics_summary_in_payload(clean_payload)
            for col in RAW_56_COLUMNS:
                if col == "rera_id":
                    continue
                setattr(raw_row, col, clean_payload.get(col))
            restored_from_ref.append(rid)
        else:
            for col in TRANSFORMED_JSON_RESET_COLS:
                setattr(raw_row, col, None)
            cleared_analytics_cols.append(rid)

    all_projects = db.query(Project).order_by(Project.rera_id.asc()).all()
    backfilled_ids: List[str] = []

    for proj in all_projects:
        rid = (proj.rera_id or "").strip().upper()
        if not rid or rid in raw_by_id:
            continue
        payload = build_clean_raw_payload_from_project(proj)
        reg = (payload.get("registration_number") or "").strip().upper()
        if reg and reg in seen_reg_nums:
            payload["registration_number"] = rid
            reg = rid
        if reg:
            seen_reg_nums.add(reg)
        assert_no_analytics_summary_in_payload(payload)
        raw_obj = ProjectRaw(**payload)
        db.add(raw_obj)
        raw_by_id[rid] = raw_obj
        backfilled_ids.append(rid)

    db.flush()

    # Final safety verification over all projects_raw rows
    for raw_row in db.query(ProjectRaw).all():
        payload = {col: getattr(raw_row, col, None) for col in RAW_56_COLUMNS}
        assert_no_analytics_summary_in_payload(payload)

    return {
        "restored_from_reference": sorted(restored_from_ref),
        "cleared_unrecoverable_analytics_json": sorted(cleared_analytics_cols),
        "backfilled_from_projects_count": len(backfilled_ids),
        "total_projects_raw": db.query(ProjectRaw).count(),
        "total_projects": db.query(Project).count(),
    }


def main() -> None:
    default_ref = Path(
        r"C:\Users\vsjc\.gemini\antigravity\brain\7b5082c7-bc4b-4443-8be5-8ec5911d4058\.user_uploaded\media_1797055550375_0ee737bc.txt"
    )
    ref_path = Path(sys.argv[1]) if len(sys.argv) > 1 else (default_ref if default_ref.exists() else None)
    db = SessionLocal()
    try:
        summary = sync_projects_raw(db, reference_tsv_path=ref_path)
        db.commit()
        print(json.dumps(summary, indent=2))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
