"""Scraper job management API routes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.storage import TEMP_DIR
from app.database.session import get_db
from app.repositories.scraper_repository import ScraperRepository
from app.schemas.scraper import (
    JobScrapedDataResponse,
    ScrapedProjectItem,
    ScrapeJobResponse,
    ScrapeLogResponse,
    ScrapePreviewRequest,
    ScrapePreviewResponse,
    StartJobRequest,
)
from app.services.export_service import (
    RAW_56_COLUMNS,
    projects_raw_to_csv_bytes,
    projects_raw_to_excel_bytes,
    sanitize_filename_part,
)
from app.services.scraper_service import ScraperService

router = APIRouter(prefix="/scraper", tags=["Scraper Control"])


@router.post("/preview", response_model=ScrapePreviewResponse)
def preview_scraping_job(req: ScrapePreviewRequest, db: Session = Depends(get_db)):
    """Preview matching projects already present in local database based on selected filters."""
    from app.models.models import Project

    query = db.query(Project)

    if req.search_query:
        sq = f"%{req.search_query.strip()}%"
        query = query.filter(
            (Project.rera_id.ilike(sq)) | (Project.project_name.ilike(sq))
        )
    if req.district_name and req.district_name.lower() not in ("all", "select district", ""):
        query = query.filter(Project.district.ilike(f"%{req.district_name.strip()}%"))
    if req.pincode:
        query = query.filter(Project.pin_code.ilike(f"%{req.pincode.strip()}%"))

    total_matching = query.count()
    matching_projects = query.order_by(Project.last_modified.desc()).limit(20).all()

    existing_list = []
    for p in matching_projects:
        existing_list.append({
            "rera_id": p.rera_id,
            "project_name": p.project_name,
            "district": p.district,
            "pincode": p.pin_code,
            "last_modified": p.last_modified,
            "proposed_completion_date": str(p.project_completion_date_revised or p.project_completion_date_original or ""),
            "status": "EXISTING_IN_DB",
        })

    return ScrapePreviewResponse(
        matching_in_database=total_matching,
        existing_projects=existing_list,
        sample_records=existing_list[:5],
        filters_applied={
            "district_name": req.district_name,
            "search_query": req.search_query,
            "pincode": req.pincode,
            "completion_date": req.completion_date,
            "project_type_category": req.project_type_category,
        },
    )


@router.post("/start", response_model=ScrapeJobResponse, status_code=status.HTTP_201_CREATED)
def start_scraping_job(req: StartJobRequest):
    """Launch an asynchronous scraping job with isolated state persistence."""
    service = ScraperService.get_instance()
    try:
        job_dto = service.start_job(req)
        return job_dto
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(ve)
        )
    except Exception as err:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to initialize scrape job: {err}"
        )


def _serialize_job(
    job: Any,
    latest_warn: Optional[str] = None,
    db: Optional[Session] = None,
) -> ScrapeJobResponse:
    """Convert ScrapeJob ORM object to ScrapeJobResponse with real warning/error context."""
    dto = ScrapeJobResponse.model_validate(job)
    summary = dto.summary_json or {}
    dto.latest_warning_or_error = (
        dto.error_message
        or summary.get("latest_warning_or_error")
        or latest_warn
    )
    if db is not None:
        from app.models.models import ProjectRaw

        export_ids = _resolve_job_export_rera_ids(db, job)
        if export_ids:
            dto.exportable_count = (
                db.query(ProjectRaw.rera_id)
                .filter(ProjectRaw.rera_id.in_(export_ids))
                .count()
            )
        else:
            dto.exportable_count = 0
    else:
        dto.exportable_count = dto.projects_extracted or 0
    if dto.status in ("PENDING", "STARTING", "RUNNING", "CANCELLING"):
        dto.completed_at = None
    return dto


@router.get("/jobs", response_model=List[ScrapeJobResponse])
def list_scraping_jobs(db: Session = Depends(get_db)):
    """List all past and active scraping jobs."""
    repo = ScraperRepository(db)
    jobs = repo.list_jobs()
    warnings_map = repo.get_latest_warnings_map([j.job_id for j in jobs])
    return [_serialize_job(j, warnings_map.get(j.job_id), db=db) for j in jobs]


@router.delete("/jobs", status_code=status.HTTP_200_OK)
def clear_scraping_job_history(db: Session = Depends(get_db)):
    """Clear all past scraping job history from the database."""
    repo = ScraperRepository(db)
    cleared_count = repo.clear_all_jobs(include_running=False)
    return {"message": f"Successfully cleared {cleared_count} scraping jobs from history.", "cleared_count": cleared_count}


@router.delete("/jobs/{job_id}", status_code=status.HTTP_200_OK)
def delete_single_scraping_job(job_id: str, db: Session = Depends(get_db)):
    """Delete a single scraping job record and its logs."""
    repo = ScraperRepository(db)
    success = repo.delete_job(job_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scrape job '{job_id}' not found."
        )
    return {"message": f"Job '{job_id}' deleted successfully.", "job_id": job_id}


@router.get("/jobs/{job_id}", response_model=ScrapeJobResponse)
def get_scraping_job(job_id: str, db: Session = Depends(get_db)):
    """Get metadata and current status for a specific scraping job."""
    repo = ScraperRepository(db)
    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scrape job '{job_id}' not found."
        )
    warnings_map = repo.get_latest_warnings_map([job.job_id])
    return _serialize_job(job, warnings_map.get(job.job_id), db=db)


@router.get("/logs/{job_id}", response_model=List[ScrapeLogResponse])
def get_job_logs(job_id: str, db: Session = Depends(get_db)):
    """Retrieve operational execution logs for a job."""
    repo = ScraperRepository(db)
    return repo.get_logs(job_id)


@router.post("/cancel/{job_id}")
def cancel_scraping_job(job_id: str, db: Session = Depends(get_db)):
    """Request graceful cancellation of a running scraping job."""
    service = ScraperService.get_instance()
    success = service.cancel_job(job_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job '{job_id}' is not currently running or cannot be cancelled."
        )
    job = ScraperRepository(db).get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' no longer exists.",
        )
    return {
        "message": f"Cancellation request processed for job '{job_id}'",
        "status": job.status,
    }


@router.post("/retry/{job_id}", response_model=ScrapeJobResponse, status_code=status.HTTP_201_CREATED)
def retry_scraping_job(job_id: str):
    """Retry failed projects or pages of a previous job."""
    service = ScraperService.get_instance()
    try:
        new_job_dto = service.retry_job(job_id)
        return new_job_dto
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve)
        )
    except Exception as err:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retry scrape job: {err}"
        )


_EXTRACTED_RECORD_STATUSES = frozenset({
    "SCRAPED_OK",
    "UPDATED_SCRAPED_OK",
    "UPDATED_RESCRAPED",
    "UPDATED_RESCRAPPED",
})
_COMPLETED_JOB_STATUSES = frozenset({"COMPLETED", "COMPLETED_WITH_ERRORS"})


def _get_job_resume_chain(db: Optional[Session], job: Any) -> List[Any]:
    """Return chronological [root_ancestor, ..., job] along resume_from_job_id links."""
    chain = [job]
    if db is None:
        return chain

    from app.models.models import ScrapeJob

    visited = {getattr(job, "job_id", None)}
    current = job
    while len(chain) < 25:
        filters = getattr(current, "filters_json", None) or {}
        parent_id = filters.get("resume_from_job_id") or filters.get("resume_checkpoint_job_id")
        if not parent_id or parent_id in visited:
            break
        parent_job = db.query(ScrapeJob).filter(ScrapeJob.job_id == parent_id).first()
        if not parent_job:
            break
        visited.add(parent_id)
        chain.append(parent_job)
        current = parent_job

    chain.reverse()
    return chain


def _extract_single_job_records(job: Any) -> List[Dict[str, Any]]:
    summary = job.summary_json or {}
    project_records = list(summary.get("project_records") or [])
    if not project_records and isinstance(summary.get("project_details"), dict):
        project_records = list(summary["project_details"].values())

    if not project_records:
        chk_file = TEMP_DIR / f"checkpoint_{job.job_id}.json"
        if chk_file.exists():
            try:
                with open(chk_file, "r", encoding="utf-8") as f:
                    chk_data = json.load(f)
                for sp in chk_data.get("scraped_projects") or []:
                    project_records.append({
                        "rera_id": sp.get("rera_id") or sp.get("Registration Number"),
                        "project_name": sp.get("project_name") or sp.get("Project Name"),
                        "status": "SCRAPED_OK",
                        "action": "Scraped",
                    })
            except Exception:
                pass
    return project_records


def _extract_job_project_records(job: Any, db: Optional[Session] = None) -> List[Dict[str, Any]]:
    """Collect deduplicated per-project records across a job's resume chain (oldest -> newest)."""
    chain = _get_job_resume_chain(db, job)
    merged: Dict[str, Dict[str, Any]] = {}
    anonymous_records: List[Dict[str, Any]] = []

    for node in chain:
        node_completed = str(getattr(node, "status", "") or "").upper() in _COMPLETED_JOB_STATUSES
        for rec in _extract_single_job_records(node):
            item = dict(rec)
            item["_job_completed"] = node_completed
            item["_source_job_id"] = getattr(node, "job_id", None)
            rid = str(item.get("rera_id") or "").strip().upper()
            if not rid:
                anonymous_records.append(item)
                continue
            prev = merged.get(rid)
            prev_st = str((prev or {}).get("status") or "").upper()
            new_st = str(item.get("status") or "").upper()
            # Keep extracted status if a later resume check only skipped unchanged record
            if prev is not None and prev_st in _EXTRACTED_RECORD_STATUSES and new_st == "UNCHANGED_SKIPPED":
                continue
            merged[rid] = item

    return list(merged.values()) + anonymous_records


def _resolve_job_export_rera_ids(db: Session, job: Any) -> List[str]:
    """Resolve the exact deduplicated list of RERA IDs to export for a job (resume-chain aware)."""
    chain = _get_job_resume_chain(db, job)
    extracted_ids: List[str] = []
    seen_extracted = set()
    skipped_ids: List[str] = []
    seen_skipped = set()

    for node in chain:
        node_completed = str(getattr(node, "status", "") or "").upper() in _COMPLETED_JOB_STATUSES
        for rec in _extract_single_job_records(node):
            rid = str(rec.get("rera_id") or "").strip().upper()
            if not rid:
                continue
            st = str(rec.get("status") or "").upper()
            if st in _EXTRACTED_RECORD_STATUSES or (st == "NEW" and node_completed):
                if rid not in seen_extracted:
                    seen_extracted.add(rid)
                    extracted_ids.append(rid)
            elif st == "UNCHANGED_SKIPPED" and node is job:
                if rid not in seen_skipped:
                    seen_skipped.add(rid)
                    skipped_ids.append(rid)

    if extracted_ids:
        return extracted_ids
    return skipped_ids


@router.get("/jobs/{job_id}/projects", response_model=JobScrapedDataResponse)
def get_job_scraped_projects(job_id: str, db: Session = Depends(get_db)):
    """Retrieve full project details and extraction decisions for a scraping job."""
    from app.models.models import Project, ScrapeJob

    job = db.query(ScrapeJob).filter(ScrapeJob.job_id == job_id).first()
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scrape job '{job_id}' not found."
        )

    project_records = _extract_job_project_records(job, db=db)

    # Build decision lookup by rera_id
    decisions_by_id: Dict[str, Dict[str, Any]] = {}
    for pr in project_records:
        rid = str(pr.get("rera_id") or "").strip().upper()
        if rid:
            decisions_by_id[rid] = pr

    # Find project rows from PostgreSQL DB
    rera_ids = list(decisions_by_id.keys())
    db_projects: List[Project] = []
    if rera_ids:
        db_projects = db.query(Project).filter(Project.rera_id.in_(rera_ids)).all()

    # Map db_projects by rera_id
    db_map = {p.rera_id.strip().upper(): p for p in db_projects if p.rera_id}

    items: List[ScrapedProjectItem] = []
    processed_ids = set()

    for rid, dec in decisions_by_id.items():
        processed_ids.add(rid)
        p = db_map.get(rid)
        source_status = str(dec.get("status") or "").upper()
        node_completed = bool(dec.get("_job_completed")) or job.status in ("COMPLETED", "COMPLETED_WITH_ERRORS")
        decision_status = source_status
        if source_status == "NEW":
            if not (p and node_completed):
                continue
            decision_status = "SCRAPED_OK"
        elif source_status == "UPDATED_SCRAPED_OK":
            if not p:
                continue
            decision_status = "UPDATED_RESCRAPED"
        elif source_status == "UPDATED_RESCRAPED":
            updated_success = dec.get("action") == "Re-scraped" or (
                job.status in ("COMPLETED", "COMPLETED_WITH_ERRORS") and p is not None
            )
            if not updated_success:
                continue
        elif source_status == "UPDATED_RESCRAPPED":
            if not p:
                continue
            decision_status = "UPDATED_RESCRAPED"
        elif source_status == "SCRAPED_OK":
            if not p:
                continue
        elif source_status not in ("UNCHANGED_SKIPPED", "FAILED"):
            continue

        raw = None
        if p:
            raw = {
                "rera_id": p.rera_id,
                "project_name": p.project_name,
                "project_status": p.project_status,
                "project_type": p.project_type,
                "district": p.district,
                "taluka": p.taluka,
                "locality": p.locality,
                "village": p.village,
                "address": getattr(p, "address", None),
                "street_name": getattr(p, "street_name", None),
                "state_ut": p.state_ut,
                "pin_code": p.pin_code,
                "promoter_details": p.promoter_details,
                "total_land_area": p.total_land_area,
                "aggregate_area": p.aggregate_area,
                "permissible_builtup_area": p.permissible_builtup_area,
                "sanctioned_builtup_area": p.sanctioned_builtup_area,
                "project_completion_date_original": str(p.project_completion_date_original or ""),
                "project_completion_date_revised": str(p.project_completion_date_revised or ""),
                "boundaries_east": p.boundaries_east,
                "boundaries_west": p.boundaries_west,
                "boundaries_north": p.boundaries_north,
                "boundaries_south": p.boundaries_south,
                "bank_name": p.bank_name,
                "ifsc_code": p.ifsc_code,
                "bank_address": p.bank_address,
                "bhk_details": p.bhk_details,
                "building_details": p.building_details,
                "summary_of_apartments": p.summary_of_apartments,
                "all_parking_details": p.all_parking_details,
                "last_modified": p.last_modified,
                "commencing_from": p.commencing_from,
                "leftmost_date": p.leftmost_date,
                "ending_with": p.ending_with,
                "cert_date_source": getattr(p, "cert_date_source", None),
                "cert_extraction_status": getattr(p, "cert_extraction_status", None),
            }

        total_bldgs = 0
        if p and p.building_details and isinstance(p.building_details, dict):
            id_list = p.building_details.get("Identification of Building", [])
            total_bldgs = len(id_list) if isinstance(id_list, list) else 1

        completion_date = (
            p.project_completion_date_revised or p.project_completion_date_original
        ) if p else None
        items.append(ScrapedProjectItem(
            rera_id=rid,
            project_name=p.project_name if p else dec.get("project_name", ""),
            project_status=p.project_status if p else None,
            project_type=p.project_type if p else None,
            district=p.district if p else job.district_name,
            taluka=p.taluka if p else None,
            locality=p.locality if p else None,
            pin_code=p.pin_code if p else None,
            promoter_details=p.promoter_details if p else None,
            proposed_completion_date=str(completion_date) if completion_date else None,
            last_modified=p.last_modified if p else dec.get("website_last_modified"),
            website_last_modified=dec.get("website_last_modified"),
            stored_last_modified=dec.get("existing_last_modified") or dec.get("stored_last_modified"),
            action=dec.get("action", "Scraped"),
            decision_status=decision_status,
            total_buildings=total_bldgs,
            bank_name=p.bank_name if p else None,
            raw_data=raw,
        ))

    # Fallback to include any db_projects
    for p in db_projects:
        rid_up = (p.rera_id or "").strip().upper()
        if rid_up not in processed_ids:
            processed_ids.add(rid_up)
            total_bldgs = 0
            if p.building_details and isinstance(p.building_details, dict):
                id_list = p.building_details.get("Identification of Building", [])
                total_bldgs = len(id_list) if isinstance(id_list, list) else 1
            raw = {
                "rera_id": p.rera_id,
                "project_name": p.project_name,
                "project_status": p.project_status,
                "district": p.district,
                "promoter_details": p.promoter_details,
                "bank_name": p.bank_name,
                "building_details": p.building_details,
                "bhk_details": p.bhk_details,
                "last_modified": p.last_modified,
            }
            items.append(ScrapedProjectItem(
                rera_id=p.rera_id,
                project_name=p.project_name,
                project_status=p.project_status,
                project_type=p.project_type,
                district=p.district,
                taluka=p.taluka,
                locality=p.locality,
                pin_code=p.pin_code,
                promoter_details=p.promoter_details,
                proposed_completion_date=str(p.project_completion_date_revised or p.project_completion_date_original or ""),
                last_modified=p.last_modified,
                action="Scraped & Committed",
                decision_status="SCRAPED_OK",
                total_buildings=total_bldgs,
                bank_name=p.bank_name,
                raw_data=raw,
            ))

    export_files = {
        "csv": f"/api/scraper/jobs/{job_id}/export?format=csv",
        "excel": f"/api/scraper/jobs/{job_id}/export?format=excel",
    }

    scraped_count = sum(
        1 for it in items
        if it.decision_status in ("UPDATED_RESCRAPED", "UPDATED_RESCRAPPED", "SCRAPED_OK")
    )
    skipped_count = sum(1 for it in items if it.decision_status == "UNCHANGED_SKIPPED")
    failed_count = sum(1 for it in items if it.decision_status == "FAILED")

    return JobScrapedDataResponse(
        job_id=job.job_id,
        district_name=job.district_name,
        total_count=len(items),
        scraped_count=scraped_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        projects=items,
        export_files=export_files,
    )


@router.get("/jobs/{job_id}/export")
def export_scraping_job_data(
    job_id: str,
    format: str = Query("csv", pattern="^(csv|csv-projects|excel|xlsx)$"),
    db: Session = Depends(get_db),
):
    """Export validated 56-column raw dataset from projects_raw for a scraping job (CSV or XLSX only)."""
    from app.models.models import ProjectRaw, ScrapeJob

    job = db.query(ScrapeJob).filter(ScrapeJob.job_id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    normalized_fmt = format.lower()
    fmt = "csv" if normalized_fmt in ("csv", "csv-projects") else "xlsx"

    raw_dist = (job.district_name or "").strip()
    clean_dist = (
        sanitize_filename_part(raw_dist)
        if raw_dist and raw_dist.lower() not in ("all", "all districts", "all / any district", "")
        else ""
    )

    rera_ids = _resolve_job_export_rera_ids(db, job)

    projects: List[ProjectRaw] = []
    if rera_ids:
        projects = (
            db.query(ProjectRaw)
            .filter(ProjectRaw.rera_id.in_(rera_ids))
            .order_by(ProjectRaw.rera_id.asc())
            .all()
        )
    elif (job.projects_extracted or 0) > 0:
        query = db.query(ProjectRaw)
        if clean_dist:
            query = query.filter(ProjectRaw.district.ilike(f"%{raw_dist}%"))
        projects = query.order_by(ProjectRaw.rera_id.asc()).all()

    file_stem = f"MahaRERA_{clean_dist}_{job_id}_raw_56col" if clean_dist else f"MahaRERA_{job_id}_raw_56col"

    try:
        if fmt == "csv":
            payload_bytes, exported_count = projects_raw_to_csv_bytes(projects)
            media_type = "text/csv; charset=utf-8"
            ext = "csv"
        else:
            payload_bytes, exported_count = projects_raw_to_excel_bytes(projects)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "xlsx"
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err)) from err

    return Response(
        content=payload_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{file_stem}.{ext}"',
            "X-Exported-Count": str(exported_count),
            "X-Column-Count": str(len(RAW_56_COLUMNS)),
        },
    )

