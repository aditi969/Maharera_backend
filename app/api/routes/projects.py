"""Projects API routes (analytics endpoints on `projects` + strict 56-col raw endpoints on `projects_raw`)."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.storage import CSV_EXPORTS_DIR, EXCEL_EXPORTS_DIR
from app.database.session import get_db
from app.models.models import ProjectRaw
from app.schemas.project import ProjectListResponse, ProjectResponse
from app.services.export_service import (
    RAW_56_COLUMNS,
    project_raw_to_ordered_dict,
    sanitize_filename_part,
    write_projects_raw_csv,
    write_projects_raw_excel,
)
from app.services.project_service import ProjectService

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("", response_model=ProjectListResponse)
def list_projects(
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page"),
    search: Optional[str] = Query(default=None, description="Search project name, RERA ID, or promoter"),
    district: Optional[str] = Query(default=None, description="Filter by district"),
    status: Optional[str] = Query(default=None, description="Filter by status (e.g. Active, Completed)"),
    project_type: Optional[str] = Query(default=None, description="Filter by project type"),
    sort_by: str = Query(default="date_of_registration", description="Sort field"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$", description="Sort direction"),
    db: Session = Depends(get_db),
):
    """List MahaRERA projects with filtering, full-text search, and pagination."""
    service = ProjectService(db)
    return service.list_projects(
        page=page,
        page_size=page_size,
        search=search,
        district=district,
        status=status,
        project_type=project_type,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


def _apply_raw_filters(
    query,
    district: Optional[str] = None,
    status_filter: Optional[str] = None,
    project_type: Optional[str] = None,
    search: Optional[str] = None,
    rera_ids: Optional[str] = None,
):
    if rera_ids:
        id_list = [rid.strip() for rid in rera_ids.split(",") if rid.strip()]
        if id_list:
            query = query.filter(ProjectRaw.rera_id.in_(id_list))
    if district and district.strip().lower() not in ("all", "all districts", "all / any district", ""):
        query = query.filter(ProjectRaw.district.ilike(f"%{district.strip()}%"))
    if status_filter and status_filter.strip().lower() not in ("all", "all statuses", ""):
        query = query.filter(ProjectRaw.project_status.ilike(f"%{status_filter.strip()}%"))
    if project_type and project_type.strip():
        query = query.filter(ProjectRaw.project_type.ilike(f"%{project_type.strip()}%"))
    if search and search.strip():
        s = f"%{search.strip()}%"
        query = query.filter(
            or_(
                ProjectRaw.project_name.ilike(s),
                ProjectRaw.rera_id.ilike(s),
                ProjectRaw.registration_number.ilike(s),
                ProjectRaw.promoter_details.ilike(s),
            )
        )
    return query


def _list_raw_projects_response(
    db: Session,
    page: int,
    page_size: int,
    search: Optional[str],
    district: Optional[str],
    status_filter: Optional[str],
    project_type: Optional[str],
    rera_ids: Optional[str] = None,
) -> Dict[str, Any]:
    query = _apply_raw_filters(
        db.query(ProjectRaw),
        district=district,
        status_filter=status_filter,
        project_type=project_type,
        search=search,
        rera_ids=rera_ids,
    )
    total = query.count()
    total_pages = math.ceil(total / page_size) if page_size > 0 else 0
    offset = max(0, (page - 1) * page_size)
    rows = (
        query.order_by(ProjectRaw.rera_id.asc())
        .offset(offset)
        .limit(page_size)
        .all()
    )
    return {
        "data": [project_raw_to_ordered_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "columns": list(RAW_56_COLUMNS),
    }


@router.get("/raw/filters")
def get_raw_project_filters(db: Session = Depends(get_db)):
    """Return distinct districts, statuses, and total record count from projects_raw."""
    total = db.query(func.count(ProjectRaw.rera_id)).scalar() or 0
    district_rows = (
        db.query(ProjectRaw.district, func.count(ProjectRaw.rera_id))
        .filter(ProjectRaw.district.isnot(None), func.trim(ProjectRaw.district) != "")
        .group_by(ProjectRaw.district)
        .order_by(func.count(ProjectRaw.rera_id).desc())
        .all()
    )
    status_rows = (
        db.query(ProjectRaw.project_status, func.count(ProjectRaw.rera_id))
        .filter(ProjectRaw.project_status.isnot(None), func.trim(ProjectRaw.project_status) != "")
        .group_by(ProjectRaw.project_status)
        .order_by(func.count(ProjectRaw.rera_id).desc())
        .all()
    )
    return {
        "total": int(total),
        "columns": list(RAW_56_COLUMNS),
        "districts": [{"district": d, "count": int(cnt)} for d, cnt in district_rows],
        "statuses": [{"status": s, "count": int(cnt)} for s, cnt in status_rows],
    }


@router.get("/raw")
def list_raw_projects(
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page"),
    search: Optional[str] = Query(default=None, description="Search project name, RERA ID, or promoter"),
    district: Optional[str] = Query(default=None, description="Filter by district"),
    status: Optional[str] = Query(default=None, description="Filter by status"),
    project_type: Optional[str] = Query(default=None, description="Filter by project type"),
    rera_ids: Optional[str] = Query(default=None, description="Optional comma-separated RERA IDs"),
    db: Session = Depends(get_db),
):
    """List raw 56-column projects directly from projects_raw."""
    return _list_raw_projects_response(
        db=db,
        page=page,
        page_size=page_size,
        search=search,
        district=district,
        status_filter=status,
        project_type=project_type,
        rera_ids=rera_ids,
    )


@router.get("/processed")
def list_processed_projects(
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page"),
    search: Optional[str] = Query(default=None, description="Search project name, RERA ID, or promoter"),
    district: Optional[str] = Query(default=None, description="Filter by district"),
    status: Optional[str] = Query(default=None, description="Filter by status"),
    project_type: Optional[str] = Query(default=None, description="Filter by project type"),
    db: Session = Depends(get_db),
):
    """List 56-column raw projects from projects_raw for Scraper Control raw-data browsing."""
    return _list_raw_projects_response(
        db=db,
        page=page,
        page_size=page_size,
        search=search,
        district=district,
        status_filter=status,
        project_type=project_type,
    )


def _query_raw_projects_for_export(
    db: Session,
    district: Optional[str],
    status_filter: Optional[str],
    project_type: Optional[str],
    search: Optional[str],
    rera_ids: Optional[str] = None,
) -> List[ProjectRaw]:
    query = _apply_raw_filters(
        db.query(ProjectRaw),
        district=district,
        status_filter=status_filter,
        project_type=project_type,
        search=search,
        rera_ids=rera_ids,
    )
    return query.order_by(ProjectRaw.rera_id.asc()).all()


def _build_export_filename(district: Optional[str], status_filter: Optional[str], ext: str) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    parts = ["MahaRERA"]
    clean_dist = sanitize_filename_part(district or "")
    clean_status = sanitize_filename_part(status_filter or "")
    if clean_dist and clean_dist.lower() not in ("all", "all_districts", "all_any_district"):
        parts.append(clean_dist)
    else:
        parts.append("All_Projects")
    if clean_status and clean_status.lower() not in ("all", "all_statuses"):
        parts.append(clean_status)
    parts.append("raw_56col")
    parts.append(timestamp)
    return f"{'_'.join(parts)}.{ext}"


@router.get("/export/csv")
@router.get("/raw/export/csv")
def export_projects_csv(
    district: Optional[str] = Query(default=None),
    status_param: Optional[str] = Query(default=None, alias="status"),
    project_type: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    rera_ids: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Export filtered raw projects from projects_raw to a validated 56-column CSV file."""
    projects = _query_raw_projects_for_export(db, district, status_param, project_type, search, rera_ids)
    export_filename = _build_export_filename(district, status_param, "csv")
    try:
        export_path, exported_count = write_projects_raw_csv(projects, CSV_EXPORTS_DIR / export_filename)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err)) from err

    return FileResponse(
        path=str(export_path),
        filename=export_filename,
        media_type="text/csv; charset=utf-8",
        headers={
            "X-Exported-Count": str(exported_count),
            "X-Column-Count": str(len(RAW_56_COLUMNS)),
        },
    )


@router.get("/export/excel")
@router.get("/raw/export/excel")
def export_projects_excel(
    district: Optional[str] = Query(default=None),
    status_param: Optional[str] = Query(default=None, alias="status"),
    project_type: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    rera_ids: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Export filtered raw projects from projects_raw to a validated 56-column XLSX workbook."""
    projects = _query_raw_projects_for_export(db, district, status_param, project_type, search, rera_ids)
    export_filename = _build_export_filename(district, status_param, "xlsx")
    try:
        export_path, exported_count = write_projects_raw_excel(projects, EXCEL_EXPORTS_DIR / export_filename)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err)) from err

    return FileResponse(
        path=str(export_path),
        filename=export_filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "X-Exported-Count": str(exported_count),
            "X-Column-Count": str(len(RAW_56_COLUMNS)),
        },
    )


@router.get("/locations")
def get_project_locations(
    district: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    project_type: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Retrieve projects with district data for district-level map plotting."""
    service = ProjectService(db)
    return service.get_locations(district=district, status=status, project_type=project_type)


@router.get("/{rera_id}", response_model=ProjectResponse)
def get_project(rera_id: str, db: Session = Depends(get_db)):
    """Retrieve comprehensive project profile by RERA registration ID."""
    service = ProjectService(db)
    project = service.get_project(rera_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with RERA ID '{rera_id}' was not found in the database.",
        )
    return project
