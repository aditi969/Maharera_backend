"""Scraper job management API routes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
import json
import re
import pandas as pd

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.core.storage import CSV_PROCESSED_DIR, EXCEL_PROCESSED_DIR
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


def _serialize_job(job: Any, latest_warn: Optional[str] = None) -> ScrapeJobResponse:
    """Convert ScrapeJob ORM object to ScrapeJobResponse with real warning/error context."""
    dto = ScrapeJobResponse.model_validate(job)
    summary = dto.summary_json or {}
    dto.latest_warning_or_error = (
        dto.error_message
        or summary.get("latest_warning_or_error")
        or latest_warn
    )
    if dto.status in ("PENDING", "STARTING", "RUNNING", "CANCELLING"):
        dto.completed_at = None
    return dto


@router.get("/jobs", response_model=List[ScrapeJobResponse])
def list_scraping_jobs(db: Session = Depends(get_db)):
    """List all past and active scraping jobs."""
    repo = ScraperRepository(db)
    jobs = repo.list_jobs()
    warnings_map = repo.get_latest_warnings_map([j.job_id for j in jobs])
    return [_serialize_job(j, warnings_map.get(j.job_id)) for j in jobs]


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
    return _serialize_job(job, warnings_map.get(job.job_id))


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

    summary = job.summary_json or {}
    project_records = summary.get("project_records") or []
    if not project_records and isinstance(summary.get("project_details"), dict):
        project_records = list(summary["project_details"].values())

    # Also inspect checkpoint file on disk if summary was empty
    if not project_records:
        from app.core.storage import TEMP_DIR
        import json as _json
        chk_file = TEMP_DIR / f"checkpoint_{job_id}.json"
        if chk_file.exists():
            try:
                with open(chk_file, "r", encoding="utf-8") as f:
                    chk_data = _json.load(f)
                    if chk_data.get("scraped_projects"):
                        for sp in chk_data["scraped_projects"]:
                            project_records.append({
                                "rera_id": sp.get("rera_id") or sp.get("Registration Number"),
                                "project_name": sp.get("project_name") or sp.get("Project Name"),
                                "status": "SCRAPED_OK",
                                "action": "Scraped",
                            })
            except Exception:
                pass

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
        decision_status = source_status
        if source_status == "NEW":
            if not (p and job.status in ("COMPLETED", "COMPLETED_WITH_ERRORS")):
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
        "json": f"/api/scraper/jobs/{job_id}/export?format=json",
        "sql": f"/api/scraper/jobs/{job_id}/export?format=sql",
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
    format: str = Query("csv", pattern="^(csv|excel|xlsx|json|sql)$"),
    db: Session = Depends(get_db)
):
    """Export or download complete dataset extracted for a scraping job."""
    from app.models.models import Project, ScrapeJob

    job = db.query(ScrapeJob).filter(ScrapeJob.job_id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    fmt = "xlsx" if format in ("excel", "xlsx") else format.lower()
    raw_dist = (job.district_name or "").strip()
    clean_dist = (
        re.sub(r'[^\w\-]+', '_', raw_dist).strip('_')
        if raw_dist and raw_dist.lower() not in ("all", "all districts", "all / any district", "")
        else ""
    )
    filters = job.filters_json or {}
    raw_q = str(filters.get("search_query") or "").strip()
    raw_pin = str(filters.get("pincode") or "").strip()
    clean_q = re.sub(r'[^\w\-]+', '_', raw_q).strip('_')[:30] if raw_q else ""
    clean_pin = re.sub(r'[^\w\-]+', '_', raw_pin).strip('_') if raw_pin else ""
    scrape_all = bool(filters.get("scrape_all_pages") or not job.end_page or job.end_page <= 0)
    start_p = job.start_page or 1
    page_tag = f"{start_p}_to_All" if scrape_all else f"{start_p}_to_{job.end_page}"

    folder_name = (
        clean_dist
        if clean_dist
        else (f"Search_{clean_q}" if clean_q else (f"Pincode_{clean_pin}" if clean_pin else "All_Maharashtra"))
    )
    name_parts = []
    if clean_dist:
        name_parts.append(clean_dist)
    if clean_q:
        name_parts.append(f"Query_{clean_q}")
    if clean_pin:
        name_parts.append(f"Pin_{clean_pin}")
    if not name_parts:
        name_parts.append("Maharashtra")
    name_parts.append(f"Pages_{page_tag}")
    expected_prefix = "_".join(name_parts)

    # 1. Search disk for generated output files matching THIS job's exact scope/page range
    search_dirs = [
        CSV_PROCESSED_DIR / folder_name if fmt in ("csv", "sql") else EXCEL_PROCESSED_DIR / folder_name,
        CSV_PROCESSED_DIR if fmt in ("csv", "sql") else EXCEL_PROCESSED_DIR,
    ]
    for d in search_dirs:
        if not d.exists():
            continue
        for f in d.glob(f"*{job_id}*.{fmt}"):
            if not f.name.startswith("failed_"):
                return FileResponse(str(f), filename=f.name, media_type="application/octet-stream")

        exact_file = d / f"{expected_prefix}.{fmt}"
        if exact_file.exists() and not exact_file.name.startswith("failed_"):
            return FileResponse(str(exact_file), filename=exact_file.name, media_type="application/octet-stream")

        for f in d.glob(f"*Pages_{page_tag}*.{fmt}"):
            if f.name.startswith("failed_"):
                continue
            if not clean_dist or clean_dist.lower() in f.name.lower():
                return FileResponse(str(f), filename=f.name, media_type="application/octet-stream")

    # 2. Dynamic generation fallback directly from database
    summary = job.summary_json or {}
    project_records = summary.get("project_records") or []
    rera_ids = [pr.get("rera_id") for pr in project_records if pr.get("rera_id")]

    query = db.query(Project)
    if rera_ids:
        query = query.filter(Project.rera_id.in_(rera_ids))
    elif job.district_name and job.district_name.lower() not in ("all", "all / any district", ""):
        query = query.filter(Project.district.ilike(f"%{job.district_name.strip()}%"))

    projects = query.all()

    rows = []
    for p in projects:
        rows.append({
            "rera_id": p.rera_id,
            "registration_number": p.registration_number,
            "project_name": p.project_name,
            "project_status": p.project_status,
            "project_type": p.project_type,
            "district": p.district,
            "taluka": p.taluka,
            "locality": p.locality,
            "address": getattr(p, "address", None),
            "street_name": getattr(p, "street_name", None),
            "pin_code": p.pin_code,
            "promoter_details": p.promoter_details,
            "project_completion_date_original": str(p.project_completion_date_original or ""),
            "project_completion_date_revised": str(p.project_completion_date_revised or ""),
            "bank_name": p.bank_name,
            "ifsc_code": p.ifsc_code,
            "bank_address": p.bank_address,
            "last_modified": p.last_modified,
            "commencing_from": p.commencing_from,
            "leftmost_date": p.leftmost_date,
            "ending_with": p.ending_with,
            "cert_date_source": getattr(p, "cert_date_source", None),
            "cert_extraction_status": getattr(p, "cert_extraction_status", None),
        })
    df = pd.DataFrame(rows)

    if fmt == "csv":
        csv_bytes = df.to_csv(index=False).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="MahaRERA_{clean_dist}_{job_id}.csv"'}
        )
    elif fmt == "xlsx":
        import io
        buf = io.BytesIO()
        df.to_excel(buf, index=False, engine="openpyxl")
        buf.seek(0)
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="MahaRERA_{clean_dist}_{job_id}.xlsx"'}
        )
    elif fmt == "json":
        return Response(
            content=json.dumps(rows, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="MahaRERA_{clean_dist}_{job_id}.json"'}
        )
    else:
        sql_lines = [f"-- MahaRERA SQL Export for Job {job_id} ({job.district_name})", "BEGIN;"]
        for p in projects:
            p_n = (p.project_name or "").replace("'", "''")
            p_d = (p.district or "").replace("'", "''")
            p_s = (p.project_status or "").replace("'", "''")
            sql_lines.append(f"INSERT INTO projects (rera_id, project_name, district, project_status) VALUES ('{p.rera_id}', '{p_n}', '{p_d}', '{p_s}') ON CONFLICT (rera_id) DO NOTHING;")
        sql_lines.append("COMMIT;")
        return Response(
            content="\n".join(sql_lines).encode("utf-8"),
            media_type="text/plain",
            headers={"Content-Disposition": f'attachment; filename="MahaRERA_{clean_dist}_{job_id}.sql"'}
        )

