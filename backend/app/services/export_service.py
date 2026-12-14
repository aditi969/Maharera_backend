"""Strict 56-column raw data serialization, validation, and CSV/XLSX export engine."""
from __future__ import annotations

import ast
import csv
import io
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from openpyxl import Workbook, load_workbook

from app.models.models import ProjectRaw

EXCEL_CHUNK_LIMIT = 32000
EXCEL_CELL_MAX = 32767
_ILLEGAL_EXCEL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

RAW_56_COLUMNS: Tuple[str, ...] = (
    "registration_number",
    "date_of_registration",
    "rera_id",
    "project_location",
    "project_type",
    "project_name",
    "survey_no",
    "permissible_builtup_area",
    "sanctioned_builtup_area",
    "total_land_area",
    "aggregate_area",
    "land_area_applied",
    "project_completion_date_original",
    "project_completion_date_revised",
    "longitude",
    "latitude",
    "has_investors",
    "state_ut",
    "district",
    "project_district",
    "taluka",
    "village",
    "address",
    "street_name",
    "pin_code",
    "boundaries_east",
    "boundaries_west",
    "boundaries_south",
    "boundaries_north",
    "boundaries_north_part2",
    "promoter_details",
    "promoter_details_part2",
    "promoter_details_part3",
    "promoter_details_part4",
    "promoter_details_part5",
    "bhk_details",
    "bhk_details_part2",
    "bhk_details_part3",
    "bhk_details_part4",
    "bhk_details_part5",
    "building_details",
    "summary_of_apartments",
    "past_experience_info",
    "litigations",
    "all_parking_details",
    "bank_name",
    "ifsc_code",
    "bank_address",
    "project_status",
    "locality",
    "organization",
    "last_modified",
    "commencing_from",
    "leftmost_date",
    "ending_with",
    "cert_date_source",
)

assert len(RAW_56_COLUMNS) == 56, "RAW_56_COLUMNS must contain exactly 56 columns"
assert len(set(RAW_56_COLUMNS)) == 56, "RAW_56_COLUMNS must not contain duplicates"

CHUNKED_SLOT_GROUPS: Dict[str, Tuple[str, ...]] = {
    "boundaries_north": ("boundaries_north", "boundaries_north_part2"),
    "promoter_details": (
        "promoter_details",
        "promoter_details_part2",
        "promoter_details_part3",
        "promoter_details_part4",
        "promoter_details_part5",
    ),
    "bhk_details": (
        "bhk_details",
        "bhk_details_part2",
        "bhk_details_part3",
        "bhk_details_part4",
        "bhk_details_part5",
    ),
}

STRICT_JSON_FIELDS = frozenset({
    "promoter_details",
    "bhk_details",
    "building_details",
    "summary_of_apartments",
    "all_parking_details",
})

OPTIONAL_JSON_FIELDS = frozenset({
    "past_experience_info",
    "litigations",
})

_ANALYTICS_SUMMARY_KEYS = frozenset({
    "bhk_configurations",
    "bhk_wise_min_max_area",
    "greater_than_3bhk_units",
    "total_parking_slots",
    "total_covered_parking",
    "total_open_parking",
    "total_buildings",
    "total_units",
})


def sanitize_filename_part(value: str) -> str:
    """Return a filesystem-safe token for download filenames."""
    return re.sub(r"[^\w\-]+", "_", (value or "").strip()).strip("_")


def clean_excel_text(value: str) -> str:
    """Remove illegal XML control characters while preserving commas, quotes, and newlines."""
    return _ILLEGAL_EXCEL_CHARS_RE.sub("", value)


def _is_empty_marker(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() in ("", "None", "nan", "NaN", "null")
    return False


def _try_parse_structured(text: str) -> Tuple[bool, Any]:
    """Parse JSON or Python literal dict/list string without mutating structure."""
    stripped = text.strip()
    if not stripped or stripped[0] not in ("{", "["):
        return False, text
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, (dict, list)):
            return True, parsed
    except Exception:
        pass
    try:
        parsed = ast.literal_eval(stripped)
        if isinstance(parsed, (dict, list)):
            return True, parsed
    except Exception:
        pass
    return False, text


def serialize_raw_scalar(value: Any) -> str:
    """Convert a raw scalar or structured value into its canonical string representation."""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return clean_excel_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    text = str(value)
    if text.strip() in ("None", "nan", "NaN"):
        return ""
    return clean_excel_text(text)


def normalize_json_text(value: Any, *, force_json_only: bool = False) -> str:
    """Normalize dict/list or Python-dict repr strings into valid escaped JSON strings."""
    if _is_empty_marker(value):
        return ""
    if isinstance(value, (dict, list)):
        return clean_excel_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    text = clean_excel_text(str(value).strip())
    ok, parsed = _try_parse_structured(text)
    if ok:
        return clean_excel_text(json.dumps(parsed, ensure_ascii=False, separators=(",", ":")))
    if force_json_only and text == "{}":
        return "{}"
    return text


def pack_into_fixed_slots(text: str, slot_names: Tuple[str, ...], limit: int = EXCEL_CHUNK_LIMIT) -> Dict[str, str]:
    """Pack a string across fixed _partN columns without exceeding the column set."""
    result = {name: "" for name in slot_names}
    if not text:
        return result
    if len(text) <= limit:
        result[slot_names[0]] = text
        return result

    chunks = [text[i : i + limit] for i in range(0, len(text), limit)]
    for idx, slot_name in enumerate(slot_names):
        if idx < len(chunks):
            if idx == len(slot_names) - 1 and len(chunks) > len(slot_names):
                result[slot_name] = "".join(chunks[idx:])
            else:
                result[slot_name] = chunks[idx]
    return result


def project_raw_to_ordered_dict(row: ProjectRaw) -> Dict[str, str]:
    """Serialize a ProjectRaw ORM row into an exact 56-column ordered dictionary."""
    raw_map: Dict[str, str] = {}
    for col in RAW_56_COLUMNS:
        raw_map[col] = serialize_raw_scalar(getattr(row, col, ""))

    # Recombine multi-part fields, normalize JSON where applicable, and pack cleanly into fixed slots
    for base_col, slot_names in CHUNKED_SLOT_GROUPS.items():
        combined = "".join(raw_map[slot] for slot in slot_names if raw_map[slot])
        if base_col in STRICT_JSON_FIELDS and combined:
            combined = normalize_json_text(combined, force_json_only=True)
        packed = pack_into_fixed_slots(combined, slot_names, limit=EXCEL_CHUNK_LIMIT)
        raw_map.update(packed)

    for json_col in ("building_details", "summary_of_apartments", "all_parking_details"):
        if raw_map[json_col]:
            raw_map[json_col] = normalize_json_text(raw_map[json_col], force_json_only=True)

    for opt_col in OPTIONAL_JSON_FIELDS:
        if raw_map[opt_col]:
            raw_map[opt_col] = normalize_json_text(raw_map[opt_col], force_json_only=False)

    return {col: raw_map[col] for col in RAW_56_COLUMNS}


def _check_no_analytics_summary(parsed: Any, col_name: str, rera_id: str) -> None:
    if not isinstance(parsed, dict):
        return
    overlap = _ANALYTICS_SUMMARY_KEYS.intersection(parsed.keys())
    if overlap:
        raise ValueError(
            f"Validation failed for {rera_id} column '{col_name}': "
            f"analytics summary keys detected ({sorted(overlap)}) instead of raw scraped JSON."
        )
    if col_name == "building_details" and "buildings" in parsed and isinstance(parsed["buildings"], list):
        raise ValueError(
            f"Validation failed for {rera_id} column 'building_details': "
            "analytics-transformed 'buildings' list detected instead of raw scraped JSON."
        )
    if col_name == "summary_of_apartments" and {"units", "configurations"}.issubset(parsed.keys()):
        raise ValueError(
            f"Validation failed for {rera_id} column 'summary_of_apartments': "
            "analytics-transformed 'units'/'configurations' summary detected instead of raw scraped JSON."
        )


def assert_no_analytics_summary_in_payload(row: Dict[str, Any]) -> None:
    """Reject analytics-transformed summary payloads before storing in projects_raw."""
    rera_id = str(row.get("rera_id") or "UNKNOWN")
    for col_name in ("building_details", "summary_of_apartments", "all_parking_details"):
        val = row.get(col_name)
        if not val:
            continue
        ok, parsed = _try_parse_structured(str(val))
        if ok:
            _check_no_analytics_summary(parsed, col_name, rera_id)

    for base_col in ("promoter_details", "bhk_details"):
        slots = CHUNKED_SLOT_GROUPS[base_col]
        combined = "".join(str(row.get(s) or "") for s in slots)
        if not combined:
            continue
        ok, parsed = _try_parse_structured(combined)
        if ok:
            _check_no_analytics_summary(parsed, base_col, rera_id)


def validate_raw_export_rows(
    rows: List[Dict[str, str]],
    expected_count: int,
    *,
    reject_analytics_summary: bool = True,
) -> None:
    """Enforce all 56-column, JSON, uniqueness, and record-count invariants before export."""
    if len(RAW_56_COLUMNS) != 56:
        raise ValueError(f"Expected 56 columns, found {len(RAW_56_COLUMNS)}.")
    if len(rows) != expected_count:
        raise ValueError(f"Record count mismatch: DB returned {expected_count} rows, serializer produced {len(rows)}.")

    seen_rera_ids = set()
    seen_reg_nums = set()

    for idx, row in enumerate(rows):
        keys = tuple(row.keys())
        if keys != RAW_56_COLUMNS:
            raise ValueError(
                f"Row {idx} schema mismatch: expected exact 56 columns in reference order, got {len(keys)} columns."
            )
        if any(not k or str(k).startswith("Unnamed:") for k in keys):
            raise ValueError(f"Row {idx} contains invalid/unnamed column headers.")

        rera_id = (row.get("rera_id") or "").strip()
        reg_num = (row.get("registration_number") or "").strip()
        if not rera_id:
            raise ValueError(f"Row {idx} is missing rera_id.")
        if rera_id in seen_rera_ids:
            raise ValueError(f"Duplicate rera_id detected in export: '{rera_id}'.")
        seen_rera_ids.add(rera_id)

        if reg_num:
            if reg_num in seen_reg_nums:
                raise ValueError(f"Duplicate registration_number detected in export: '{reg_num}'.")
            seen_reg_nums.add(reg_num)

        # Validate unsplit JSON columns
        for col_name in ("building_details", "summary_of_apartments", "all_parking_details"):
            val = row[col_name]
            if val:
                try:
                    parsed = json.loads(val)
                except Exception as exc:
                    raise ValueError(f"Invalid JSON in '{col_name}' for {rera_id}: {exc}") from exc
                if reject_analytics_summary:
                    _check_no_analytics_summary(parsed, col_name, rera_id)

        # Validate recombined multi-part JSON columns
        for base_col in ("promoter_details", "bhk_details"):
            combined = "".join(row[slot] for slot in CHUNKED_SLOT_GROUPS[base_col] if row[slot])
            if combined:
                try:
                    parsed = json.loads(combined)
                except Exception as exc:
                    raise ValueError(f"Invalid JSON in '{base_col}' for {rera_id}: {exc}") from exc
                if reject_analytics_summary:
                    _check_no_analytics_summary(parsed, base_col, rera_id)


def _verify_csv_bytes(csv_bytes: bytes, expected_count: int) -> None:
    text = csv_bytes.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""))
    all_rows = list(reader)
    if not all_rows:
        raise ValueError("Generated CSV verification failed: file is empty.")
    header = tuple(all_rows[0])
    if header != RAW_56_COLUMNS:
        raise ValueError(f"Generated CSV header mismatch: got {len(header)} columns.")
    data_rows = all_rows[1:]
    if len(data_rows) != expected_count:
        raise ValueError(f"Generated CSV row count mismatch: expected {expected_count}, got {len(data_rows)}.")
    for idx, r in enumerate(data_rows):
        if len(r) != 56:
            raise ValueError(f"Generated CSV row {idx} has {len(r)} values instead of 56.")


def _verify_xlsx_bytes(xlsx_bytes: bytes, expected_count: int) -> None:
    wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    try:
        if wb.sheetnames != ["RERA_Projects"]:
            raise ValueError(f"Generated XLSX worksheet mismatch: expected ['RERA_Projects'], got {wb.sheetnames}.")
        ws = wb["RERA_Projects"]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header = tuple(str(c or "") for c in next(rows_iter))
        except StopIteration as exc:
            raise ValueError("Generated XLSX verification failed: missing header row.") from exc
        if header != RAW_56_COLUMNS:
            raise ValueError(f"Generated XLSX header mismatch: got {len(header)} columns.")
        row_count = 0
        for row in rows_iter:
            if len(row) != 56:
                raise ValueError(f"Generated XLSX row {row_count} has {len(row)} columns instead of 56.")
            row_count += 1
        if row_count != expected_count:
            raise ValueError(f"Generated XLSX row count mismatch: expected {expected_count}, got {row_count}.")
    finally:
        wb.close()


def prepare_validated_raw_rows(
    projects: Sequence[ProjectRaw],
    *,
    reject_analytics_summary: bool = True,
) -> List[Dict[str, str]]:
    """Serialize and validate raw project rows prior to CSV or Excel file generation."""
    ordered_rows = [project_raw_to_ordered_dict(p) for p in projects]
    validate_raw_export_rows(
        ordered_rows,
        expected_count=len(projects),
        reject_analytics_summary=reject_analytics_summary,
    )
    return ordered_rows


def projects_raw_to_csv_bytes(
    projects: Sequence[ProjectRaw],
    *,
    reject_analytics_summary: bool = True,
) -> Tuple[bytes, int]:
    """Generate and verify UTF-8-SIG CSV bytes with exact 56-column structure."""
    rows = prepare_validated_raw_rows(projects, reject_analytics_summary=reject_analytics_summary)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    writer.writerow(RAW_56_COLUMNS)
    for row in rows:
        writer.writerow([row[col] for col in RAW_56_COLUMNS])

    csv_bytes = buf.getvalue().encode("utf-8-sig")
    _verify_csv_bytes(csv_bytes, expected_count=len(rows))
    return csv_bytes, len(rows)


def projects_raw_to_excel_bytes(
    projects: Sequence[ProjectRaw],
    *,
    reject_analytics_summary: bool = True,
) -> Tuple[bytes, int]:
    """Generate and verify a genuine single-sheet .xlsx workbook with exact 56 columns."""
    rows = prepare_validated_raw_rows(projects, reject_analytics_summary=reject_analytics_summary)

    wb = Workbook()
    ws = wb.active
    ws.title = "RERA_Projects"
    ws.append(list(RAW_56_COLUMNS))

    col_max_lens = [len(col) for col in RAW_56_COLUMNS]
    for row in rows:
        row_vals = []
        for idx, col in enumerate(RAW_56_COLUMNS):
            val = row[col]
            if len(val) > EXCEL_CELL_MAX:
                raise ValueError(
                    f"Excel cell length limit exceeded in column '{col}' for RERA ID '{row['rera_id']}' "
                    f"({len(val)} > {EXCEL_CELL_MAX} chars)."
                )
            row_vals.append(val)
            if idx < len(col_max_lens) and len(val) > col_max_lens[idx]:
                col_max_lens[idx] = min(len(val), 45)
        ws.append(row_vals)

    # Store all cells as explicit strings so identifiers/pincodes preserve exact formatting
    for excel_row in ws.iter_rows(min_row=2, max_row=len(rows) + 1, min_col=1, max_col=56):
        for cell in excel_row:
            cell.number_format = "@"

    for idx, col_cells in enumerate(ws.iter_cols(min_row=1, max_row=1, min_col=1, max_col=56)):
        col_letter = col_cells[0].column_letter
        ws.column_dimensions[col_letter].width = min(max(col_max_lens[idx] + 3, 14), 45)

    out = io.BytesIO()
    wb.save(out)
    xlsx_bytes = out.getvalue()
    _verify_xlsx_bytes(xlsx_bytes, expected_count=len(rows))
    return xlsx_bytes, len(rows)


def write_projects_raw_csv(projects: Sequence[ProjectRaw], output_path: Path) -> Tuple[Path, int]:
    """Write validated 56-column UTF-8-SIG CSV to disk."""
    csv_bytes, count = projects_raw_to_csv_bytes(projects)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(csv_bytes)
    return output_path, count


def write_projects_raw_excel(projects: Sequence[ProjectRaw], output_path: Path) -> Tuple[Path, int]:
    """Write validated 56-column .xlsx workbook to disk."""
    xlsx_bytes, count = projects_raw_to_excel_bytes(projects)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(xlsx_bytes)
    return output_path, count
